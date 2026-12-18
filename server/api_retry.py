"""Administrator-requested OpenAI image retries with one-attempt execution."""
import asyncio, base64, io, json, logging, math, os, re, threading, time, uuid
from pathlib import Path
import httpx
from .api_dispatch import ParallelJobs
from PIL import Image
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from .cloud_gpu import protect_secret
from .image_background import request_image, PreflightError, ORCHESTRATOR
from .database import CONNECTION_ERRORS
from . import local_io

MODEL=os.environ.get('FRAMEWEAVE_IMAGE_MODEL','').strip()
LOCK_ID=817462255

class RetrySelection(BaseModel):
    ids:list[str]=Field(max_length=10000)
    single_job_id:str|None=None
    expected_status:str|None=None

def register(app,db,admin,data):
    with db() as c:
        c.execute('CREATE TABLE IF NOT EXISTS api_retry_links(source_id TEXT PRIMARY KEY, retry_id TEXT UNIQUE NOT NULL, actor_id TEXT NOT NULL, created REAL NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS api_retry_backoff(retry_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, next_at REAL NOT NULL, attempts INTEGER NOT NULL)')

    def candidates(c,since=None,until=None,job_id=None):
        conditions=["j.status IN ('failed','uncertain','succeeded','cancelled')" if job_id else "j.status='failed'",
          "j.preset IN ('codex-image-v1','codex-edit-v1')",
          "NOT EXISTS (SELECT 1 FROM api_retry_links l WHERE l.source_id=j.id AND l.retry_id<>j.id)"]
        if not job_id:conditions.extend(["COALESCE(j.cancel_requested,0)=0", "NOT EXISTS (SELECT 1 FROM media m WHERE m.job_id=j.id)"])
        values=[]
        if job_id:conditions.append('j.id=?');values.append(job_id)
        if since is not None:conditions.append('j.created>=?');values.append(since)
        if until is not None:conditions.append('j.created<?');values.append(until)
        rows=c.execute('SELECT j.* FROM jobs j WHERE '+' AND '.join(conditions)+' ORDER BY j.created,j.id',values).fetchall()
        good=[]; missing=0
        for row in rows:
            try:
                params=json.loads(row['params']); ids=params.get('image_ids') or ([row['image_id']] if row['image_id'] else [])
                if len(ids)>5 or (row['preset']=='codex-edit-v1' and not ids):raise ValueError('invalid references')
                for mid in ids:
                    ref=c.execute('SELECT id,path,size FROM media WHERE id=? AND user_id=? AND job_id IS NULL',(mid,row['user_id'])).fetchone()
                    if not ref or not local_io.available(ref['path'],ref['size'],ref['id']) or not Path(ref['path']).is_file():raise ValueError('missing reference')
                if not str(params.get('prompt','')).strip():raise ValueError('missing prompt')
                good.append((row,params,ids))
            except (ValueError,TypeError,KeyError,OSError):missing+=1
        return good,missing

    @app.get('/api/admin/api-retry/preview')
    def preview(since:float|None=None,until:float|None=None,job_id:str|None=None,u=Depends(admin)):
        if any(v is not None and (not math.isfinite(v) or v<0) for v in (since,until)) or (since is not None and until is not None and since>=until):
            raise HTTPException(400,'请选择有效的开始和结束时间')
        with db() as c:
            rows,missing=candidates(c,since,until,job_id)
            configured=bool(MODEL and ORCHESTRATOR and c.execute('SELECT 1 FROM voice_settings WHERE id=1').fetchone())
        return {'count':len(rows),'ids':[r['id'] for r,_,_ in rows],'skipped_missing':missing,'configured':configured,'model':MODEL,
                'uncertain':bool(job_id and rows and rows[0][0]['status']=='uncertain'), 'source_status':rows[0][0]['status'] if job_id and rows else None}

    @app.post('/api/admin/api-retry/submit')
    def submit(body:RetrySelection,u=Depends(admin)):
        if not MODEL or not ORCHESTRATOR:
            raise HTTPException(503,'请先配置图像模型和响应模型')
        if body.single_job_id is not None and body.ids!=[body.single_job_id]:raise HTTPException(400,'单任务重试参数不匹配')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if not c.execute('SELECT 1 FROM voice_settings WHERE id=1').fetchone():raise HTTPException(400,'请先在配音设置中保存 OpenAI API Key')
            rows,missing=candidates(c,job_id=body.single_job_id);selected=set(body.ids);rows=[item for item in rows if item[0]['id'] in selected and (body.expected_status is None or item[0]['status']==body.expected_status)];now=time.time();created=[]
            reused=[]
            for index,(row,params,ids) in enumerate(rows):
                source=row['id']
                recover=bool(row['status']=='uncertain' and params.get('provider')=='openai_api' and (str(row['prompt_id'] or '').startswith('resp_') or load_response_id(source)))
                reuse=(row['status']=='failed' and not row['cancel_requested']) or recover
                jid=source if reuse else uuid.uuid4().hex
                if reuse:
                    params.setdefault('retry_previous_provider',params.get('provider'))
                    if row['prompt_id']:params['retry_previous_prompt_id']=row['prompt_id']
                params.update(provider='openai_api',api_model=MODEL,retry_source_id=source,image_ids=ids)
                if recover:
                    changed=c.execute("UPDATE jobs SET status='queued',error=NULL,started=NULL,worker_id=NULL,updated=?,queue_order=? WHERE id=? AND status='uncertain' AND COALESCE(cancel_requested,0)=0",(now,now+index*.000001,source))
                    if changed.rowcount!=1:continue
                    reused.append(source)
                elif reuse:
                    if row['error']:
                        c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(source,now,'failed','API 重试前的失败信息：'+str(row['error'])[:500]))
                    changed=c.execute("UPDATE jobs SET params=?,status='queued',error=NULL,started=NULL,prompt_id=NULL,worker_id=NULL,updated=?,queue_order=? WHERE id=? AND status='failed' AND COALESCE(cancel_requested,0)=0",(json.dumps(params,ensure_ascii=False),now,now+index*.000001,source))
                    if changed.rowcount!=1:continue
                    if local_io.ENABLED:c.execute('DELETE FROM public.frameweave_response_receipts WHERE job_id=?',(source,))
                    reused.append(source)
                else:
                    c.execute('INSERT INTO jobs(id,user_id,request_key,preset,params,image_id,status,created,updated,queue_order) VALUES(?,?,?,?,?,?,?,?,?,?)',
                        (jid,row['user_id'],'api-retry-'+source,row['preset'],json.dumps(params,ensure_ascii=False),ids[0] if ids else None,'queued',now+index*.000001,now,now+index*.000001))
                if not recover:
                    c.execute('INSERT INTO api_retry_links(source_id,retry_id,actor_id,created) VALUES(?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET retry_id=excluded.retry_id,actor_id=excluded.actor_id,created=excluded.created',(source,jid,u['id'],now))
                elif not c.execute('SELECT 1 FROM api_retry_links WHERE retry_id=?',(jid,)).fetchone():
                    c.execute('INSERT INTO api_retry_links(source_id,retry_id,actor_id,created) VALUES(?,?,?,?)',(source,jid,u['id'],now))
                c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(jid,now,'queued',('继续查询已提交的 API 结果' if recover else '管理员 '+u['name']+' 发起 API 重试；原任务 '+source)))
                created.append(jid)
        return {'submitted':len(created),'retry_ids':created,'reused_ids':reused,'skipped_missing':missing}

    def fail_job(jid,state,message):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');row=c.execute('SELECT status,cancel_requested FROM jobs WHERE id=?',(jid,)).fetchone()
            if not row or row['status'] not in ('assigned','running','collecting'):return
            if row['cancel_requested']:state='cancelled';message='任务已取消'
            now=time.time();c.execute('UPDATE jobs SET status=?,error=?,updated=? WHERE id=?',(state,message,now,jid))
            c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(jid,now,state,message))

    response_dir=data/'api-response-ids'

    def response_path(jid):
        if not re.fullmatch(r'[0-9a-f]{32}',jid):raise ValueError('Invalid task id')
        return response_dir/(jid+'.json')

    def load_response_id(jid):
        if local_io.ENABLED:return local_io.receipt(db,jid)
        try:
            value=json.loads(response_path(jid).read_text(encoding='utf-8'))['response_id']
        except FileNotFoundError:return None
        if not isinstance(value,str) or not re.fullmatch(r'resp_[A-Za-z0-9_-]{1,200}',value):
            raise ValueError('Invalid saved response id')
        return value

    def save_response_id(jid,response_id):
        if local_io.ENABLED:
            local_io.receipt(db,jid,response_id)
            return
        existing=load_response_id(jid)
        if existing:
            if existing!=response_id:raise ValueError('Response id conflict')
            return
        response_dir.mkdir(parents=True,exist_ok=True)
        path=response_path(jid)
        temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            with temporary.open('x',encoding='utf-8') as f:
                json.dump({'response_id':response_id},f)
                f.flush()
                os.fsync(f.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def defer_connection(jid):
        # The preflight failed or the TCP/TLS connection was never established.
        # No request was submitted, so it is safe to keep the same task queued.
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute("SELECT status,cancel_requested FROM jobs WHERE id=?",(jid,)).fetchone()
            if not row or row['status'] not in ('assigned','running') or row['cancel_requested']:return
            previous=c.execute('SELECT attempts FROM api_retry_backoff WHERE retry_id=?',(jid,)).fetchone()
            attempts=(previous['attempts'] if previous else 0)+1
            delay=min(300,30*(2**min(attempts-1,4)))
            now=time.time()
            c.execute("UPDATE jobs SET status='queued',started=NULL,error=?,updated=? WHERE id=?",('API 连接暂不可用，任务保留排队，将自动重新连接。',now,jid))
            c.execute('INSERT INTO api_retry_backoff(retry_id,next_at,attempts) VALUES(?,?,?) ON CONFLICT(retry_id) DO UPDATE SET next_at=excluded.next_at,attempts=excluded.attempts',(jid,now+delay,attempts))

    def cleanup_response_ids():
        if not response_dir.exists():return
        for path in response_dir.glob('*.json'):
            if not re.fullmatch(r'[0-9a-f]{32}',path.stem):continue
            with db() as c:
                row=c.execute('SELECT status FROM jobs WHERE id=?',(path.stem,)).fetchone()
            if not row or row['status'] in ('succeeded','failed','cancelled'):
                try:path.unlink(missing_ok=True)
                except OSError:logging.warning('Could not remove completed API response marker')

    def claim():
        try:
            control=json.loads((Path(os.environ.get('COMFYLAN_QUEUE_DATA',data))/'api-retry-control.json').read_text(encoding='utf-8'))
            if control.get('paused',False):return None
        except FileNotFoundError:pass
        except (OSError,ValueError):return None
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute("SELECT * FROM jobs WHERE status='queued' AND id IN (SELECT retry_id FROM api_retry_links) AND NOT EXISTS (SELECT 1 FROM api_retry_backoff b WHERE b.retry_id=jobs.id AND b.next_at>?) ORDER BY COALESCE(queue_order,created),created,id LIMIT 1",(time.time(),)).fetchone()
            if not row or not local_io.inputs_ready(c,row):return None
            now=time.time();c.execute("UPDATE jobs SET status='assigned',started=?,updated=? WHERE id=? AND status='queued'",(now,now,row['id']))
            return dict(row)

    def run(job):
        jid=job['id'];submitted=False
        try:
            params=json.loads(job['params']);refs=[]
            with db() as c:
                row=c.execute('SELECT status,cancel_requested,prompt_id FROM jobs WHERE id=?',(jid,)).fetchone()
                if not row or row['status']!='assigned':return
                if row['cancel_requested']:
                    c.execute("UPDATE jobs SET status='cancelled',error='任务已取消',updated=? WHERE id=?",(time.time(),jid));return
                existing_id=row['prompt_id']
                durable_id=load_response_id(jid)
                if durable_id and existing_id and durable_id!=existing_id:raise ValueError('Response id conflict')
                existing_id=existing_id or durable_id
                submitted=bool(existing_id and existing_id.startswith('resp_'))
                keyrow=c.execute('SELECT secret FROM voice_settings WHERE id=1').fetchone()
                if not keyrow:raise ValueError('OpenAI API Key 未配置')
                key=protect_secret(keyrow['secret'],True)
                for mid in params.get('image_ids',[]):
                    m=c.execute('SELECT path,mime FROM media WHERE id=? AND user_id=? AND job_id IS NULL',(mid,job['user_id'])).fetchone()
                    if not m or not Path(m['path']).is_file():raise ValueError('参考图不存在')
                    content=Path(m['path']).read_bytes()
                    with Image.open(io.BytesIO(content)) as im:im.verify()
                    refs.append({'image_url':'data:'+m['mime']+';base64,'+base64.b64encode(content).decode('ascii')})
                changed=c.execute("UPDATE jobs SET status='running',updated=? WHERE id=? AND status='assigned' AND cancel_requested=0",(time.time(),jid))
                if changed.rowcount!=1:
                    c.execute("UPDATE jobs SET status='cancelled',error='任务已取消',updated=? WHERE id=? AND cancel_requested=1 AND status='assigned'",(time.time(),jid));return
            mid=uuid.uuid5(uuid.NAMESPACE_URL,'comfylan-api-retry:'+jid).hex
            path=data/'media'/(mid+'.png')
            if existing_id and existing_id.startswith('resp_') and path.is_file():
                content=path.read_bytes()
                if len(content)>60*1024*1024:raise ValueError('已保存图片过大')
                with Image.open(io.BytesIO(content)) as im:
                    if im.format!='PNG':raise ValueError('已保存图片格式不是 PNG')
                    im.verify()
            else:
                proxy=os.environ.get('FRAMEWEAVE_API_PROXY') or None
                prompt=params['prompt']; ratio=params.get('ratio')
                if ratio:prompt+='\n画面比例：'+str(ratio)
                payload={'model':MODEL,'prompt':prompt,'size':'auto','quality':'high','n':1,'output_format':'png'}
                if refs:payload['images']=refs
                endpoint='edits' if refs else 'generations'
                submitted=True
                def still_active():
                    with db() as c:
                        current=c.execute('SELECT status,cancel_requested FROM jobs WHERE id=?',(jid,)).fetchone()
                        return bool(current and current['status'] in ('running','collecting') and not current['cancel_requested'])
                def persist_id(response_id):
                    save_response_id(jid,response_id)
                    with db() as c:
                        c.execute('BEGIN IMMEDIATE')
                        changed=c.execute("UPDATE jobs SET prompt_id=?,updated=? WHERE id=? AND status='running' AND cancel_requested=0",(response_id,time.time(),jid))
                        return changed.rowcount==1
                async def send_until_deleted():
                    async with httpx.AsyncClient(proxy=proxy,trust_env=False,timeout=httpx.Timeout(600,connect=25)) as client:
                        return await request_image(client,headers={'Authorization':'Bearer '+key,'X-Client-Request-Id':jid},payload=payload,existing_id=existing_id,persist_id=persist_id,is_active=still_active)
                response=asyncio.run(send_until_deleted())
                if response is None:
                    response_path(jid).unlink(missing_ok=True)
                    return
                if response.status_code!=200:
                    try:
                        error=response.json().get('error',{});code=str(error.get('code') or error.get('type') or '')[:100]
                    except (ValueError,AttributeError):code=''
                    if code=='moderation_blocked':
                        message='OpenAI 内容审核未通过，本次未生成图片。可能与提示词或参考图有关；上游未说明具体触发原因。'
                    else:
                        suffix=('（'+code+'）') if code else ''
                        message=f'OpenAI API 返回 HTTP {response.status_code}{suffix}；请核对结果、额度和请求。'
                    fail_job(jid,'uncertain' if response.status_code>=500 else 'failed',message)
                    if response.status_code<500:response_path(jid).unlink(missing_ok=True)
                    return
                content=base64.b64decode(response.json()['data'][0]['b64_json'],validate=True)
                if len(content)>60*1024*1024:raise ValueError('返回图片过大')
                with Image.open(io.BytesIO(content)) as im:im.verify()
                with Image.open(io.BytesIO(content)) as im:
                    if im.format!='PNG':raise ValueError('返回格式不是 PNG')
                temp=path.with_suffix('.tmp')
                while True:
                    try:
                        temp.write_bytes(content);local_io.unique_output(temp,path);break
                    except OSError:
                        logging.warning('API image save deferred while storage reconnects')
                        time.sleep(3)
                        try:
                            if not still_active():
                                temp.unlink(missing_ok=True);return
                        except CONNECTION_ERRORS:pass
            def save_result():
                with db() as c:
                    c.execute('BEGIN IMMEDIATE');current=c.execute('SELECT status,cancel_requested,started FROM jobs WHERE id=?',(jid,)).fetchone()
                    if current and current['status']=='succeeded' and c.execute('SELECT 1 FROM media WHERE id=?',(mid,)).fetchone():return
                    if not current or current['status'] not in ('running','collecting','uncertain'):
                        path.unlink(missing_ok=True);return
                    if current['cancel_requested']:
                        c.execute("UPDATE jobs SET status='cancelled',error='任务已取消',updated=? WHERE id=?",(time.time(),jid));path.unlink(missing_ok=True);return
                    source_id=params.get('retry_source_id');target_id=jid;source=None
                    if source_id and source_id!=jid:
                        source=c.execute('SELECT id,status,cancel_requested,user_id,prompt_id FROM jobs WHERE id=?',(source_id,)).fetchone()
                        if source and source['status'] in ('failed','uncertain') and not source['cancel_requested'] and source['user_id']==job['user_id'] and not c.execute('SELECT 1 FROM media WHERE job_id=?',(source_id,)).fetchone():target_id=source_id
                    if not c.execute('SELECT 1 FROM media WHERE id=?',(mid,)).fetchone():c.execute('INSERT INTO media(id,user_id,path,mime,size,job_id) VALUES(?,?,?,?,?,?)',(mid,job['user_id'],str(path),'image/png',len(content),target_id))
                    now=time.time()
                    if target_id!=jid:
                        if source['prompt_id']:params.setdefault('retry_previous_prompt_id',source['prompt_id'])
                        c.execute("UPDATE jobs SET status='succeeded',params=?,error=NULL,worker_id=NULL,prompt_id=NULL,started=?,updated=? WHERE id=?",(json.dumps(params,ensure_ascii=False),current['started'] or now,now,target_id))
                        c.execute('UPDATE api_retry_links SET retry_id=? WHERE source_id=? AND retry_id=?',(target_id,target_id,jid))
                        c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(target_id,now,'succeeded','API 重试图片已校验并回填原任务；重试编号 '+jid))
                        c.execute('DELETE FROM events WHERE job_id=?',(jid,));c.execute('DELETE FROM jobs WHERE id=?',(jid,))
                    else:
                        c.execute("UPDATE jobs SET status='succeeded',error=NULL,updated=? WHERE id=?",(now,jid));c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(jid,now,'succeeded','API 图片已校验并保存'))
            while True:
                try:
                    save_result()
                    response_path(jid).unlink(missing_ok=True)
                    break
                except CONNECTION_ERRORS:
                    logging.warning('API result save deferred while database reconnects')
                    time.sleep(3)
        except Exception as exc:
            logging.exception('API retry %s failed (%s)',jid,type(exc).__name__)
            connect_failed=isinstance(exc,(PreflightError,httpx.ConnectError,httpx.ConnectTimeout,httpx.ProxyError))
            while True:
                try:
                    if connect_failed:
                        defer_connection(jid)
                    else:
                        fail_job(jid,'uncertain' if submitted else 'failed','API 请求结果未确认，请核对用量和结果；不会自动重复提交。' if submitted else 'API 任务准备失败，请检查密钥和参考图。')
                    break
                except CONNECTION_ERRORS:
                    logging.warning('API task status save deferred while database reconnects');time.sleep(3)

    def loop():
        # A PostgreSQL advisory lock ensures only one API replica owns this worker.
        while True:
            try:
                with db() as lock:
                    if getattr(lock,'dialect',None)=='postgresql' and not lock.execute('SELECT pg_try_advisory_lock(?) AS ok',(LOCK_ID,)).fetchone()['ok']:
                        lock.commit();time.sleep(10);continue
                    lock.commit()
                    with db() as c:
                        rows=c.execute("SELECT id FROM jobs WHERE id IN (SELECT retry_id FROM api_retry_links) AND status IN ('assigned','running','collecting')").fetchall()
                    for r in rows:
                        saved_id=load_response_id(r['id'])
                        with db() as c:
                            c.execute('BEGIN IMMEDIATE')
                            restored=c.execute("UPDATE jobs SET status='queued',prompt_id=COALESCE(prompt_id,?),updated=? WHERE id=? AND status IN ('assigned','running','collecting') AND (prompt_id LIKE 'resp_%' OR (? IS NOT NULL AND prompt_id IS NULL)) AND cancel_requested=0",(saved_id,time.time(),r['id'],saved_id))
                        if not restored.rowcount:fail_job(r['id'],'uncertain','API 执行器重启，结果需要核对；不会自动重复提交。')
                    with ParallelJobs() as pool:
                        next_cleanup=0
                        while True:
                            lock.execute('SELECT 1');lock.commit()
                            if time.monotonic()>=next_cleanup:
                                cleanup_response_ids();next_cleanup=time.monotonic()+60
                            # API jobs never consume subscription or local capacity slots.
                            while True:
                                job=claim()
                                if not job:break
                                pool.submit(run,job)
                            time.sleep(0.5)
            except Exception:
                logging.exception('API retry worker waiting for database');time.sleep(10)

    @app.on_event('startup')
    def start_worker():threading.Thread(target=loop,daemon=True,name='api-image-retry').start()
