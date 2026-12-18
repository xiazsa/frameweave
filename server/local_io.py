"""Local-media helpers. All archived path handling here is lexical. Never probe the UNC path."""
import os, re, stat, json, shutil, hashlib, time, uuid, logging
from pathlib import Path, PureWindowsPath
from fastapi import HTTPException

ENABLED=os.environ.get('COMFYLAN_LOCAL_STORE')=='v1' and os.environ.get('COMFYLAN_PRIVATE_CHILD')!='1'
import socket
HOST_A=os.environ.get("FRAMEWEAVE_NODE_A","NODE-A").upper()
HOST_B=os.environ.get("FRAMEWEAVE_NODE_B","NODE-B").upper()
if HOST_A==HOST_B or any(not re.fullmatch(r"[A-Z0-9][A-Z0-9_.-]{0,62}",h) for h in (HOST_A,HOST_B)):
    raise ValueError("Configure two distinct, valid controller names")
HOST=socket.gethostname().upper()
NODE={HOST_A:"node_a",HOST_B:"node_b"}.get(HOST)
ROOT=Path(os.environ.get("FRAMEWEAVE_STORE_ROOT",Path(__file__).resolve().parents[1]/"data"/"store"))
LIVE=ROOT/'live'
CANONICAL=PureWindowsPath(os.environ.get('COMFYLAN_ARCHIVE_PREFIX',''))
ALLOWED=('voice','media','canvas-files','frameweave-lab')
class Pending(Exception):pass
def mounted():
    if not ENABLED:return True
    try:
        return bool(NODE and Path(os.environ.get('COMFYLAN_DATA',''))==LIVE
             and (ROOT/'.frameweave-volume').read_text()=='frameweave-v1-'+HOST
             and LIVE.is_dir() and not (getattr(LIVE.lstat(),'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))
    except OSError:return False
def room(reserve=0):
    if not ENABLED:return True
    if not mounted():return False
    try:return min(shutil.disk_usage(ROOT).free,shutil.disk_usage(ROOT.anchor or ROOT).free)>8_000_000_000+reserve
    except OSError:return False
def admission(reserve=0):
    if not room(reserve):raise HTTPException(507,'本机文件盘空间不足或未就绪，暂缓新任务。请联系管理员。')
def local_path(value):
    if not ENABLED or value is None:return value
    p=PureWindowsPath(value)
    if not CANONICAL.is_absolute() or not str(CANONICAL).startswith('\\\\'):raise Pending()
    if p.is_relative_to(CANONICAL):r=p.relative_to(CANONICAL)
    elif p.is_relative_to(LIVE):r=p.relative_to(LIVE)
    else:raise Pending()
    if not 2<=len(r.parts)<=10 or r.parts[0] not in ALLOWED or len(r.as_posix())>235:raise Pending()
    if any(x in ('','.','..') or x[-1] in ' .' or any(ord(ch)<32 or ch in ':*?"<>|' for ch in x) or PureWindowsPath(x).is_reserved() for x in r.parts):raise Pending()
    return str(LIVE.joinpath(*r.parts))
def translate(row):
    if ENABLED and row and 'path' in row:row['path']=local_path(row['path'])
    return row
def schedule(mid):
    if not ENABLED or not mid or not re.fullmatch(r'[a-z0-9_-]{1,80}',mid):return
    try:
        f=ROOT/'state'/'repair'/(mid+'.miss')
        if not f.exists():f.touch(exist_ok=True)
    except OSError:pass
def available(path,size=None,mid=None):
    if not ENABLED:return True
    if not mounted():return False
    try:
        p=Path(local_path(path))
        info=p.stat()
        if not stat.S_ISREG(info.st_mode) or (size is not None and info.st_size!=size):raise ValueError()
        return True
    except (OSError,ValueError,Pending):
        schedule(mid)
        return False
def require(row):
    if ENABLED and not available(row['path'],row.get('size'),row.get('id')):raise Pending()
    return row['path']
def sync(path,size=None):
    if not ENABLED:return
    if not mounted():raise Pending()
    path=Path(local_path(path))
    with path.open('r+b') as f:
        if size is not None and os.fstat(f.fileno()).st_size!=size:raise Pending()
        os.fsync(f.fileno())
def before_media(statement,params):
    if not ENABLED:return
    if not re.match(r'^\s*INSERT\s+INTO\s+(?:public\.)?media(?:\s|\()',statement,re.I):return
    if len(params)<4:raise ValueError('unexpected media insert')
    # Production writers all bind id, user_id, path first. The lab binds MIME as a literal.
    p=params[2]
    if not isinstance(p,str) or not PureWindowsPath(p).is_relative_to(LIVE):raise Pending()
    size=params[3] if isinstance(params[3],int) else params[4]
    sync(p,int(size))
def inputs_ready(c,job):
    if not ENABLED:return True
    if not room(256*1024**2):return False
    params=json.loads(job['params'] or '{}')
    ids=set()
    for kind in ('image','video','audio'):
        a=params.get(kind+'_ids') or []
        ids.update(x for x in a if isinstance(x,str) and x)
        value=params.get(kind+'_id')
        if isinstance(value,str) and value:ids.add(value)
    if job.get('image_id'):ids.add(job['image_id'])
    if not ids:return True
    rows=c.execute('SELECT id,path,size FROM media WHERE user_id=? AND id IN ('+','.join('?' for _ in ids)+')',(job['user_id'],*ids)).fetchall()
    # A deleted reference is still handled by the original validation, never queued indefinitely here.
    return all(available(r['path'],r['size'],r['id']) for r in rows)
def auxiliary(c,path):
    if not ENABLED:return
    p=Path(path)
    r=PureWindowsPath(p).relative_to(LIVE).as_posix()
    if not re.fullmatch(r'(frameweave-lab/[0-9a-f]{32}/source\.png|voice/[0-9a-f]{32}\.json)',r):raise ValueError('unexpected auxiliary path')
    sync(p)
    field='at_a' if NODE=='node_a' else 'at_b'
    c.execute(f'''INSERT INTO public.frameweave_objects(rel,source,bytes,{field})
        VALUES(?,?,?,clock_timestamp())''',(r,NODE,p.stat().st_size))
def unique_output(tmp,path):
    if not ENABLED:tmp.replace(path);return
    try:tmp.rename(path)
    except FileExistsError:
        with tmp.open('rb') as a,path.open('rb') as b:
            if hashlib.file_digest(a,'sha256').digest()!=hashlib.file_digest(b,'sha256').digest():
                raise HTTPException(409,'已存在内容不同的文件，请先核对任务状态。')
        tmp.unlink(missing_ok=True)
def discard_if_uncommitted(path,exc):
    # A lost COMMIT response is not proof of rollback. Keep the sole durable file in that case.
    if path is None:return
    if ENABLED:
        import psycopg
        if isinstance(exc,(psycopg.OperationalError,psycopg.InterfaceError,ConnectionError,TimeoutError)):return
    path.unlink(missing_ok=True)
def receipt(db,jid,value=None):
    if not ENABLED:return None
    with db() as c:
        if value is not None:
            c.execute('INSERT INTO public.frameweave_response_receipts(job_id,response_id) VALUES(?,?) ON CONFLICT(job_id) DO NOTHING',(jid,value))
        row=c.execute('SELECT response_id FROM public.frameweave_response_receipts WHERE job_id=?',(jid,)).fetchone()
        if value is not None and (not row or row[0]!=value):raise ValueError('Conflicting provider receipt')
        return row[0] if row else None
def local_status():
    now=time.time()
    result=dict(enabled=ENABLED,node=NODE,mounted=mounted(),upload_ready=room(2**30))
    if not ENABLED:return result
    try:result['free']=min(shutil.disk_usage(ROOT).free,shutil.disk_usage(ROOT.anchor or ROOT).free) if result['mounted'] else 0
    except OSError:result['free']=0
    for comp in ('publish','pull','index','archive','addresses'):
        try:
            rec=json.loads((ROOT/'state'/(comp+'.json')).read_text(encoding='utf8'))
            result[comp]={k:rec[k] for k in ('ok','phase','deferred','to_a','to_b','to_archive','nohash','oldest_s','last_ok','uploaded','restored','files') if k in rec}
            result[comp]['age_s']=round(now-rec['time'])
            if not -5<=result[comp]['age_s']<=(95 if comp=='addresses' else 45):result[comp]['ok']=False
        except (ValueError,OSError,KeyError,TypeError):result[comp]={'ok':False}
    return result
def heartbeat():
    report=local_status()
    return json.dumps(dict(
        free=report.get('free',0),
        ready=bool(report.get('mounted') and report.get('upload_ready')),
        direct=all(report.get(k,{}).get('ok',False) and not report.get(k,{}).get('deferred') for k in ('publish','pull','index')),
        archive=bool(report.get('archive',{}).get('ok')),
        discovery=report.get('addresses',{}).get('phase')=='current'),separators=(',',':'))
def peer_info(encoded):
    try:
        raw=json.loads(encoded or '{}')
        return dict(ready=raw.get('ready') is True,free=max(int(raw.get('free',0)),0),direct=raw.get('direct') is True,
                    archive=raw.get('archive') is True,discovery=raw.get('discovery') is True)
    except (ValueError,TypeError,AttributeError,OverflowError):return dict(ready=False,free=0,direct=False,archive=False,discovery=False)
def transfer_ready(c,target,info):
    if not ENABLED:return True
    field={HOST_A:'at_a',HOST_B:'at_b'}.get(target)
    state=peer_info(info)
    if field is None or not state['ready'] or not state['direct']:return False
    # A planned handoff must not run ahead of media or auxiliary files. Archives are asynchronous.
    return not c.execute(f"SELECT 1 FROM public.frameweave_objects WHERE {field} IS NULL AND rel NOT LIKE 'production-backups/%' LIMIT 1").fetchone()
def pending(c):
    return dict(c.execute('''SELECT count(*) FILTER(WHERE at_a IS NULL) AS missing_a,
                count(*) FILTER(WHERE at_b IS NULL) AS missing_b,
                count(*) FILTER(WHERE archived IS NULL) AS archive,
                coalesce(sum(bytes) FILTER(WHERE archived IS NULL),0)::bigint AS archive_bytes,
                count(*) FILTER(WHERE digest IS NULL) AS hashing,
                coalesce(extract(epoch from now()-min(queued))::bigint,0) AS oldest_s
                FROM public.frameweave_objects WHERE at_a IS NULL OR at_b IS NULL OR archived IS NULL OR digest IS NULL''').fetchone())
def snapshot(c):
    rows=c.execute("SELECT node,store_info,extract(epoch from now()-seen)::bigint AS seconds FROM public.controller_readiness WHERE node IN (?,?)",(HOST_A,HOST_B)).fetchall()
    return dict(nodes={r['node']:dict(peer_info(r['store_info']),age_s=max(r['seconds'],0)) for r in rows},pending=pending(c))
def health(db):
    result=local_status()
    if not ENABLED:return result
    with db() as c:
        result.update(snapshot(c))
    return result
