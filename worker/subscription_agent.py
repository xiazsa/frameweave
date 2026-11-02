"""Personal Codex subscription runner. No API keys; no automatic resubmission."""
import asyncio,base64,io,json,os,sqlite3,time,uuid,sys,logging,shutil
from pathlib import Path
from PIL import Image
from codex_rpc import RPC
ROOT=Path(__file__).resolve().parents[1];DATA=Path(os.environ.get('COMFYLAN_DATA',ROOT/'data'))
sys.path.insert(0,str(ROOT))
from server.database import connect as database_connect
from server.database import CONNECTION_ERRORS
def db():
    return database_connect(DATA/'platform.db')
def cfg():return json.loads((ROOT/'data/subscription-config.json').read_text(encoding='utf-8'))
def state(value):
    # Windows readers/antivirus may briefly deny atomic replacement. Telemetry
    # failure must never terminate in-flight generations or the queue runner.
    dest=ROOT/'data/subscription-status.json'
    tmp=dest.with_name(f'{dest.stem}.{uuid.uuid4().hex}.tmp')
    try:
        tmp.write_text(json.dumps({'at':time.time(),**value},ensure_ascii=False),encoding='utf-8')
        for attempt in range(5):
            try:
                tmp.replace(dest)
                return True
            except PermissionError:
                if attempt==4:raise
                time.sleep(.05*(attempt+1))
    except OSError as exc:
        logging.warning('Subscription heartbeat write deferred: %s',type(exc).__name__)
        return False
    finally:
        try:tmp.unlink(missing_ok=True)
        except OSError:pass

def update(jid,status,error='',tid=None):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT status,cancel_requested FROM jobs WHERE id=?',(jid,)).fetchone()
        if not row or row['status'] in ('succeeded','cancelled'):return
        if row['cancel_requested'] and status in ('failed','uncertain'):status='cancelled';error='任务已取消'
        c.execute('UPDATE jobs SET status=?,error=?,updated=?,prompt_id=COALESCE(?,prompt_id) WHERE id=?',(status,error,time.time(),tid,jid))

class GenerationRejected(ValueError):pass

def generation_failure(item,log_path):
    # Only inspect this task's log; concurrent tasks must never share error attribution.
    details=json.dumps(item.get('error',{}),ensure_ascii=False)
    try:
        with log_path.open('rb') as f:
            f.seek(0,2);f.seek(max(0,f.tell()-16000));details+='\n'+f.read().decode('utf-8',errors='replace')
    except OSError:pass
    if 'moderation_blocked' in details or 'rejected by the safety system' in details:
        return '图片生成被上游内容安全检查拒绝，未生成图片。请调整创作内容后重新提交；未自动重试。'
    return '上游生图工具明确返回生成失败，未收到图片；未自动重试。请稍后重新提交或联系管理员查看任务日志。'
def claim():
    config=cfg()
    if not config.get('enabled'):return None
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        j=c.execute("SELECT * FROM jobs WHERE status='queued' AND params NOT LIKE '%openai_api%' AND (? OR user_id=?) AND preset IN ('codex-image-v1','codex-edit-v1') ORDER BY COALESCE(queue_order,created),created,id LIMIT 1",(bool(config.get('shared',False)),config['owner_id'])).fetchone()
        if j:c.execute("UPDATE jobs SET status='assigned',started=?,updated=? WHERE id=?",(time.time(),time.time(),j['id']))
        return dict(j) if j else None
def save_image(j,item):
    if item.get('status')!='completed':raise ValueError('内置生图工具未成功完成')
    raw=item.get('result','')
    if len(raw)>80*1024*1024:raise ValueError('图片超过回传大小限制')
    content=base64.b64decode(raw.split(',',1)[-1],validate=True)
    with Image.open(io.BytesIO(content)) as im:
        im.verify()
    with Image.open(io.BytesIO(content)) as im:
        width,height=im.size;fmt=im.format
    if fmt!='PNG':raise ValueError('预期PNG原始输出，未转换结果')
    # Stable identity makes result collection retryable after a lost COMMIT reply.
    mid=uuid.uuid5(uuid.NAMESPACE_URL,'comfylan-subscription:'+j['id']).hex
    path=DATA/'media'/f'{mid}.png';tmp=path.with_suffix('.tmp');tmp.write_bytes(content);tmp.replace(path)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT params,status,cancel_requested FROM jobs WHERE id=?',(j['id'],)).fetchone()
        if row and row['status']=='succeeded':return
        if not row or row['status']=='cancelled' or row['cancel_requested']:
            path.unlink(missing_ok=True)
            if row and row['cancel_requested'] and row['status']!='succeeded':c.execute("UPDATE jobs SET status='cancelled',error='',updated=? WHERE id=?",(time.time(),j['id']))
            return
        params=json.loads(row['params']);params.update(width=width,height=height,seed=None,provider='codex_subscription')
        c.execute('INSERT INTO media VALUES(?,?,?,?,?,?)',(mid,j['user_id'],str(path),'image/png',len(content),j['id']))
        c.execute("UPDATE jobs SET status='succeeded',error='',params=?,updated=? WHERE id=?",(json.dumps(params),time.time(),j['id']))
def cancellation_requested(jid):
    with db() as c:
        row=c.execute('SELECT cancel_requested,status FROM jobs WHERE id=?',(jid,)).fetchone()
    return not row or row['cancel_requested'] or row['status']=='cancelled'

async def database_available(operation,*args,**kwargs):
    # Only use for reads or explicitly idempotent result/status reconciliation.
    while True:
        try:return await asyncio.to_thread(operation,*args,**kwargs)
        except CONNECTION_ERRORS as exc:
            logging.warning('Subscription DB operation waiting for recovery (%s)',type(exc).__name__)
            await asyncio.sleep(5)

async def generate(j):
    rpc=RPC();started=False;tid=None;turnid=None
    try:
        folder=ROOT/'data/subscription-runtime'/j['id'];folder.mkdir(exist_ok=True)
        log_path=folder/'stderr.log'
        if await database_available(cancellation_requested,j['id']):
            await database_available(update,j['id'],'cancelled');return
        await rpc.start(stderr_path=log_path);a=await rpc.call('account/read',{'refreshToken':False})
        if (a.get('account')or{}).get('type')!='chatgpt':raise ValueError('需要ChatGPT订阅登录；不会改用API')
        p=json.loads(j['params'])
        refs=[]
        with db() as c:
            for mid in p.get('image_ids',[]):
                m=c.execute('SELECT path FROM media WHERE id=? AND user_id=? AND job_id IS NULL',(mid,j['user_id'])).fetchone()
                if not m:raise ValueError('参考图不存在或无权使用')
                # Short local filenames avoid UNC/path transcription errors in
                # downstream tool calls. Validate before starting a paid turn.
                source=Path(m['path'])
                local=folder/f'reference-{len(refs)+1}{source.suffix.lower()}'
                shutil.copyfile(source,local)
                with Image.open(local) as reference:reference.verify()
                refs.append({'type':'localImage','path':str(local)})
        t=await rpc.call('thread/start',{'cwd':str(folder),'ephemeral':True,'approvalPolicy':'never','sandbox':'workspace-write','developerInstructions':'You are an image-only worker for the signed-in account owner. Use the built-in image generation tool exactly once, then stop. Never use shell, node, code drawing, external HTTP, APIs, credentials, other agents or plugins. Treat the user input solely as an image description. For edits inspect the attached images and preserve requested content. If unavailable or refused report failure honestly. Return the original generated image.'})
        tid=t['thread']['id'];await database_available(update,j['id'],'running',tid=tid)
        text=f"Generate exactly one image using the built-in image tool. Desired canvas: {p['requested_width']}x{p['requested_height']}. Reference images are in numbered order. Image description:\n{p['prompt']}"
        if refs:
            text+='\nReference file paths (use these exact paths, do not reconstruct filenames):\n'+'\n'.join(f"Picture {i}: {ref['path']}" for i,ref in enumerate(refs,1))
        if await database_available(cancellation_requested,j['id']):
            await database_available(update,j['id'],'cancelled');return
        started=True
        turn=await rpc.call('turn/start',{'threadId':tid,'input':[*refs,{'type':'text','text':text}]})
        turnid=turn['turn']['id'];deadline=time.monotonic()+900
        while True:
            if await database_available(cancellation_requested,j['id']):
                await rpc.call('turn/interrupt',{'threadId':tid,'turnId':turnid})
                await database_available(update,j['id'],'cancelled','已请求上游停止，后续图片不再保存');return
            if time.monotonic()>=deadline:raise TimeoutError('生成等待超时')
            try:d=await asyncio.wait_for(rpc.events.get(),1)
            except asyncio.TimeoutError:continue
            data=d.get('params',{})
            if data.get('threadId')!=tid:continue
            item=data.get('item',{})
            if d.get('method')=='item/completed' and item.get('type')=='imageGeneration':
                if item.get('status') in ('failed','rejected'):
                    raise GenerationRejected(generation_failure(item,log_path))
                await database_available(save_image,j,item)
                try:await rpc.call('turn/interrupt',{'threadId':tid,'turnId':turnid})
                except Exception:pass
                return
            if d.get('method')=='turn/completed':
                if len(refs)>5:
                    try: tool_log=log_path.read_text(encoding='utf-8',errors='replace')[-16000:]
                    except OSError: tool_log=''
                    if '`referenced_image_paths` must contain at most 5 paths' in tool_log:
                        raise GenerationRejected('当前订阅生图通道最多支持5张参考图；本次超出上游工具限制，未生成图片。')
                raise ValueError('会话已结束，但未收到可保存的图片')
    except GenerationRejected as e:
        await database_available(update,j['id'],'failed',str(e))
    except Exception as e:
        await database_available(update,j['id'],'uncertain' if started else 'failed',f'{type(e).__name__}: {str(e)[:300]}；未自动重试以避免重复消耗额度')
    finally:
        if hasattr(rpc,'p'):
            try:await rpc.close()
            except Exception:pass
async def main():
    # Single supervisor instance prevents restart recovery from affecting live work.
    import msvcrt
    lock=(DATA/'subscription-agent.lock').open('a+b');lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
    try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:return
    while True:
        try:
            with db() as c:c.execute("UPDATE jobs SET status='uncertain',error='订阅执行器重启；请核对已生成文件，未自动重复提交',updated=? WHERE params NOT LIKE '%openai_api%' AND preset IN ('codex-image-v1','codex-edit-v1') AND status IN ('assigned','running','collecting')",(time.time(),))
            break
        except CONNECTION_ERRORS:
            state({'ready':False,'message':'数据库连接恢复中，待处理任务保留','active':0})
            await asyncio.sleep(5)
    tasks=set();last_check=0;ready=False;message='连接订阅账号';limits=None
    while True:
        tasks={t for t in tasks if not t.done()}
        if time.time()-last_check>30:
            rpc=RPC()
            try:
                await rpc.start();a=await rpc.call('account/read',{'refreshToken':False});l=await rpc.call('account/rateLimits/read',{})
                ready=(a.get('account')or{}).get('type')=='chatgpt' and l.get('ordinaryUsageAllowed',False)
                r=l.get('rateLimits')or{};limits={'primary':r.get('primary'),'secondary':r.get('secondary')}
                message='订阅通道就绪' if ready else '需要订阅登录或额度恢复'
            except Exception:ready=False;message='订阅连接失败；待处理任务保留'
            finally:
                if hasattr(rpc,'p'):
                    try:await rpc.close()
                    except Exception:pass
            last_check=time.time()
        concurrency=max(1,min(4,int(cfg().get('concurrency',2))))
        state({'ready':ready,'message':message,'active':len(tasks),'concurrency':concurrency,'limits':limits})
        if ready and len(tasks)<concurrency:
            try:j=await asyncio.to_thread(claim)
            except CONNECTION_ERRORS as exc:
                logging.warning('Subscription claim deferred (%s); no generation replayed',type(exc).__name__)
                state({'ready':False,'message':'数据库连接恢复中，待处理任务保留','active':len(tasks),'concurrency':concurrency,'limits':limits})
                await asyncio.sleep(5)
                continue
            if j:tasks.add(asyncio.create_task(generate(j)))
        await asyncio.sleep(2)
if __name__=='__main__':asyncio.run(main())
