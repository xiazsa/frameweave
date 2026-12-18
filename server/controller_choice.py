"""Operator preferences and readiness for two optional cloud controllers."""
import json
import logging
from . import local_io
import os

from fastapi import Depends
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

NODES = {local_io.HOST_A:'节点 A', local_io.HOST_B:'节点 B'}
LOCAL = local_io.HOST
ONLINE = "seen > CURRENT_TIMESTAMP - INTERVAL '30 seconds'"


# System status only. Business queries, advisory lock owners and provider calls
# never pass through these connections. Requires the installed psycopg 3.3 wait API.
_PROBE_SQL = """
SELECT NOT pg_is_in_recovery() AND current_setting('transaction_read_only')='off',
       (SELECT a.application_name FROM pg_locks l JOIN pg_stat_activity a ON l.pid=a.pid
        WHERE l.locktype='advisory' AND l.granted
          AND l.database=(SELECT oid FROM pg_database WHERE datname=current_database())
          AND l.classid::bigint=%s AND l.objid::bigint=%s AND l.objsubid=1)
"""
_BEAT_SQL = """
WITH stamp AS (
    SELECT LEAST(statement_timestamp(),to_timestamp(%s)) AS ts
), heartbeat AS (
    INSERT INTO public.controller_readiness AS target(node,seen,store_info)
    SELECT %s,ts,%s FROM stamp WHERE ts>statement_timestamp()-interval '15 seconds'
    ON CONFLICT(node) DO UPDATE SET seen=excluded.seen,store_info=excluded.store_info
        WHERE target.seen<=excluded.seen
    RETURNING node
)
SELECT p.preferred,r.seen IS NOT NULL,r.store_info,extract(epoch from clock_timestamp())
  FROM public.controller_preference p CROSS JOIN heartbeat h
  LEFT JOIN public.controller_readiness r ON r.node=p.preferred
      AND r.seen>statement_timestamp()-interval '30 seconds'
 WHERE p.id=1
"""
if local_io.ENABLED:
    import inspect,threading,time
    import psycopg
    from contextlib import contextmanager
    _separate = 'timeout' in inspect.signature(psycopg.Connection.wait).parameters
    class _ProbeSession(psycopg.Connection):
        budget = 6.0
        def wait(self,gen,interval=.1,timeout=None):
            # A statement_timeout alone cannot bound a late network reply.
            return super().wait(gen,interval=interval,
                                timeout=self.budget if timeout is None else min(self.budget,timeout))
    class _StatusChannel:
        def __init__(self,label,budget,limit):
            self.label=label
            self.budget=budget
            self.slots=threading.BoundedSemaphore(limit)
            self.guard=threading.Lock()
            self.idle=[]
        @contextmanager
        def borrow(self):
            if not self.slots.acquire(blocking=False):
                raise psycopg.OperationalError('Status channel busy')
            conn=None
            try:
                dsn=os.environ['COMFYLAN_DATABASE_URL']
                if os.environ.get('COMFYLAN_DB_SCHEMA','public')!='public':
                    raise psycopg.OperationalError('Wrong status schema')
                with self.guard:
                    saved=self.idle.pop() if self.idle else None
                if saved:
                    last,url,conn=saved
                    if url!=dsn or time.monotonic()-last>45 or conn.closed:
                        conn.close();conn=None
                if conn is None:
                    conn=_ProbeSession.connect(dsn,autocommit=True,prepare_threshold=None,
                        application_name='frameweave-'+self.label+'/'+local_io.NODE,
                        connect_timeout=3,target_session_attrs='read-write',keepalives=1,
                        keepalives_idle=5,keepalives_interval=3,keepalives_count=3,
                        options='-c search_path=pg_catalog,public -c lock_timeout=1800 -c statement_timeout=4000')
                    conn.budget=self.budget
                yield conn
                if not conn.closed and conn.info.transaction_status==psycopg.pq.TransactionStatus.IDLE:
                    with self.guard:
                        self.idle.append((time.monotonic(),dsn,conn))
                    conn=None
            finally:
                try:
                    if conn is not None:conn.close()
                finally:self.slots.release()
    _heart=_StatusChannel('heart',6.0,1)
    _routes=_StatusChannel('route',1.65,4)
    def _update_readiness():
        with _heart.borrow() as c:
            # Bound the timestamp by both the server's clock and a conservative
            # estimate taken at send time. A late packet cannot refresh an old
            # heartbeat over a newer one. No Windows wall clock is involved.
            if not hasattr(c,'_beat_clock'):
                at=c.execute('select extract(epoch from clock_timestamp())').fetchone()[0]
                c._beat_clock=(float(at),time.monotonic())
            info=local_io.heartbeat()
            at,t=c._beat_clock
            row=c.execute(_BEAT_SQL,(at+(time.monotonic()-t),LOCAL,info)).fetchone()
            if not row:raise psycopg.OperationalError('Stale controller report')
            c._beat_clock=(float(row[3]),time.monotonic())
            return row[:3]
    # A single fresh SELECT on the fenced writer. Never cache answers or handle
    # operations with effects here. Both requests must use this same probe.
    import concurrent.futures as _futures
    _probe_pool = _futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix='route-probe')
    _probe_limit = threading.BoundedSemaphore(4)
    def _probe_owner(key):
        with _routes.borrow() as c:
            writable,owner=c.execute(_PROBE_SQL,((key>>32)&0xffffffff,key&0xffffffff)).fetchone()
            if not writable:raise psycopg.OperationalError('No writable status source')
            return owner
    def _submit_probe(key):
        if not _probe_limit.acquire(blocking=False):return None
        try:
            future=_probe_pool.submit(_probe_owner,key)
        except BaseException:
            _probe_limit.release()
            raise
        future.add_done_callback(lambda _: _probe_limit.release())
        return future
    def _read_owner(key):
        # Race only a delayed read. The original deadline and connection cap
        # still apply. There is no implicit lease and no preferred-node fallback.
        until=time.monotonic()+1.65
        first=_submit_probe(key)
        if first is None:raise psycopg.OperationalError('Status channel busy')
        pending={first}
        try:
            if not _futures.wait(pending,timeout=.14).done:
                extra=_submit_probe(key)
                if extra is not None:pending.add(extra)
            while pending:
                left=until-time.monotonic()
                if left<=0:break
                done,waiting=_futures.wait(pending,timeout=left,return_when=_futures.FIRST_COMPLETED)
                if not done or time.monotonic()>until:break
                pending=waiting
                answers=set()
                for f in done:
                    try:answers.add(f.result())
                    except (psycopg.Error,OSError):
                        if not pending and len(done)==1:raise
                if len(answers)>1:raise psycopg.OperationalError('Owner changing')
                if answers:return answers.pop()
            raise psycopg.OperationalError('No timely owner response')
        finally:
            for f in pending:f.cancel()
else:
    _separate=False

class Selection(BaseModel):
    node: str

def tick(service):
    # Release only between operations, under the same mutex used by API actions.
    if LOCAL not in NODES or not local_io.mounted():
        with service.lock.local, service.lease.lock:
            service.lease.wait_for_preferred=True
            if service.lease.owned:
                service.close_tunnel()
                service.lease.close()
        return False
    import socket
    try:
        with socket.create_connection(('127.0.0.1',18090),timeout=1):pass
    except OSError:
        with service.lock.local, service.lease.lock:
            service.lease.wait_for_preferred=True
            if service.lease.owned:
                service.close_tunnel()
                service.lease.close()
        return False
    with service.lock.local:
        if _separate:
            row=_update_readiness()
            yield_to_peer=row[0]!=LOCAL and row[1]
            if yield_to_peer and service.lease.owned:
                with service.db() as c:
                    yield_to_peer=local_io.transfer_ready(c,row[0],row[2])
        else:
            with service.db() as c:
                c.execute("""INSERT INTO controller_readiness(node,seen,store_info) VALUES(?,CURRENT_TIMESTAMP,?)
                          ON CONFLICT(node) DO UPDATE SET seen=excluded.seen,store_info=excluded.store_info""",(LOCAL,local_io.heartbeat() if local_io.ENABLED else None))
                row=c.execute("SELECT p.preferred,r.seen IS NOT NULL,r.store_info FROM controller_preference p LEFT JOIN controller_readiness r ON r.node=p.preferred AND "+ONLINE+" WHERE p.id=1").fetchone()
                yield_to_peer=row[0]!=LOCAL and row[1]
                if yield_to_peer and service.lease.owned:
                    yield_to_peer=local_io.transfer_ready(c,row[0],row[2])
        if yield_to_peer and service.lease.owned:
            state=service.state()
            deploy=getattr(service.deployer,'thread',None)
            if state.get('phase','idle')!='idle' or (deploy and deploy.is_alive()):
                yield_to_peer=False
        with service.lease.lock:
            if yield_to_peer and service.lease.owned:
                service.close_tunnel()
                service.lease.close()
                logging.info('Cloud controller yielded to preferred node %s',row[0])
            service.lease.wait_for_preferred=yield_to_peer
            return service.lease.poll()

def install(router,service,admin,app=None):
    with service.db() as c:
        c.executescript("""CREATE TABLE IF NOT EXISTS controller_readiness(node TEXT PRIMARY KEY,seen TIMESTAMPTZ NOT NULL,store_info TEXT);
            CREATE TABLE IF NOT EXISTS controller_preference(id INTEGER PRIMARY KEY, preferred TEXT NOT NULL);""")
        c.execute("INSERT INTO controller_preference VALUES(1,?) ON CONFLICT(id) DO NOTHING",(local_io.HOST_A,))

    @router.get('/controller')
    def status():
        with service.db() as c:
            preferred=c.execute('SELECT preferred FROM controller_preference WHERE id=1').fetchone()[0]
            storage=local_io.snapshot(c) if local_io.ENABLED else None
            online={row[0] for row in c.execute('SELECT node FROM controller_readiness WHERE '+ONLINE)}
            key=service.lease.key
            owner=c.execute("""SELECT a.application_name FROM pg_locks l JOIN pg_stat_activity a ON l.pid=a.pid
                WHERE l.locktype='advisory' AND l.granted AND l.database=(SELECT oid FROM pg_database WHERE datname=current_database())
                AND l.classid::bigint=? AND l.objid::bigint=? AND l.objsubid=1""",((key>>32)&0xffffffff,key&0xffffffff)).fetchone()
        actual=owner[0].removeprefix('frameweave-controller/') if owner else None
        return dict(preferred=preferred,storage=storage,actual=actual if actual in NODES else None,nodes=[dict(id=k,name=v,online=k in online) for k,v in NODES.items()])

    if app is not None:
        @app.get('/api/platform/serving',include_in_schema=False)
        def serving():
            # A fresh read on the fenced writer per route lookup. Never advertise a preferred host without a lease.
            key=service.lease.key
            if _separate:
                try:actual_name=_read_owner(key)
                except (psycopg.Error,OSError):
                    return HTMLResponse('Controller unavailable',status_code=503,headers={'Retry-After':'2','Cache-Control':'no-store'})
                row=(actual_name,) if actual_name else None
            else:
                with service.db() as c:
                    row=c.execute("""SELECT a.application_name FROM pg_locks l JOIN pg_stat_activity a ON l.pid=a.pid
                        WHERE l.locktype='advisory' AND l.granted AND l.database=(SELECT oid FROM pg_database WHERE datname=current_database())
                        AND l.classid::bigint=? AND l.objid::bigint=? AND l.objsubid=1""",((key>>32)&0xffffffff,key&0xffffffff)).fetchone()
            owner=row[0].removeprefix('frameweave-controller/') if row else None
            return {'actual':owner if owner in NODES else None,'replica':LOCAL}

    @router.post('/controller')
    def choose(body:Selection,u=Depends(admin)):
        from fastapi import HTTPException
        if body.node not in NODES:
            raise HTTPException(422, "未知节点")
        with service.db() as c:
            c.execute("BEGIN IMMEDIATE")
            ready=c.execute("SELECT store_info FROM controller_readiness WHERE node=? AND "+ONLINE,(body.node,)).fetchone()
            if not ready:
                raise HTTPException(409,'目标节点的平台服务尚未就绪')
            if not local_io.transfer_ready(c,body.node,ready[0]):
                raise HTTPException(409,'目标机器尚未收齐文件或本地存储未就绪，请检查同步状态后重试。')
            c.execute("UPDATE controller_preference SET preferred=? WHERE id=1",(body.node,))
            c.execute("INSERT INTO cloud_audit(at,actor,action,message) VALUES(EXTRACT(EPOCH FROM CURRENT_TIMESTAMP),?,?,?)",(u['name'],'controller-preference','首选云主控设为 '+NODES[body.node]))
        return status()

    @router.get('/controller-panel',response_class=HTMLResponse)
    def panel():
        panel = PANEL.replace("__NODE_A__",local_io.HOST_A).replace("__NODE_B__",local_io.HOST_B)
        return HTMLResponse(panel,headers={'Cache-Control':'no-store'})

PANEL='<!doctype html>\n<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">\n<style>\n*{box-sizing:border-box}body{margin:0;padding:11px 15px;color:#242420;background:#fff;font:13px/1.4 system-ui,sans-serif}\nheader,.controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap}header{gap:10px}h3{font-size:16px;margin:0}\n#state,small{color:#62625f}small{font-size:12px}.controls{margin:8px 0;gap:8px}select,button{font:inherit;padding:5px 10px;border:1px solid #c8c9c3;border-radius:7px;background:white;color:inherit}\nbutton{color:#fff;background:#272723;cursor:pointer}button:disabled{opacity:.5;cursor:default}\n.grid{display:flex;flex-wrap:wrap;gap:5px 22px;border-top:1px solid #ecece9;padding-top:8px}\n.grid span{font-variant-numeric:tabular-nums}.warn{color:#934509}.good{color:#116443}#hint{display:block;margin-top:5px}\n@media(max-width:600px){body{padding:8px 12px}.controls small{display:none}header{gap:3px 8px}#state{font-size:12px}.grid{gap:3px 12px}.controls{margin:6px 0}}\n</style>\n<header><h3>云主控节点</h3><span id="state" role="status">读取中…</span></header>\n<div class="controls"><label>首选节点 <select id="nodes" aria-label="首选节点"></select></label><button id="save" disabled>保存</button><small>首选离线时由另一台接管，恢复后等文件同步完成再交接。</small></div>\n<div class="grid" aria-label="本地文件与归档状态"><span id="node_a">节点 A · 检查中</span><span id="node_b">节点 B · 检查中</span><span id="archive">共享盘 · 检查中</span></div>\n<small id="hint" aria-live="polite"></small>\n<script>\nconst url=\'/api/lan/admin/cloud/controller\',el=id=>document.getElementById(id),sel=el(\'nodes\'),btn=el(\'save\'),msg=el(\'state\')\nlet previous=\'\',saving=false,version=0,notice=\'\',until=0\nfunction write(id,text,warn){const v=el(id);v.textContent=text;v.className=warn?\'warn\':\'good\'}\nfunction status(d){\n const s=d.storage||{},q=s.pending||{},nodes=s.nodes||{}\n let delayed=false,caution=false,working=false\n for(const [id,key,label,missing] of [[\'node_a\',\'__NODE_A__\',\'节点 A\',q.missing_a],[\'node_b\',\'__NODE_B__\',\'节点 B\',q.missing_b]]){\n  const x=nodes[key]\n  if(!x||x.age_s>=30){write(id,label+\' · 等待心跳\',true);delayed=true;continue}\n  const free=(x.free/1e9).toFixed(1)\n  const issue=!x.ready?\'未就绪\':!x.direct?\'检查同步服务\':missing?\'待接收 \'+missing:!x.discovery?\'沿用原地址\':\'已同步\'\n  const w=!x.ready||!x.direct||!x.discovery||x.free<20000000000\n  caution=caution||w;working=working||Boolean(missing)\n  write(id,label+\' · 可用 \'+free+\' GB · \'+issue,w)\n }\n const a=q.archive,alive=Object.values(nodes).some(x=>x.age_s<30&&x.archive)\n write(\'archive\',a===undefined?\'共享盘 · 等待状态\':a?\'共享盘 · 待归档 \'+a+\' 份 · \'+(q.archive_bytes/1e6).toFixed(1)+\' MB\':alive?\'共享盘 · 无积压\':\'共享盘 · 检查归档服务\',!alive||Boolean(a&&q.oldest_s>75))\n const message=Date.now()<until?notice:delayed?\'请检查离线主机，确认本地盘已挂载。\':caution?\'请检查两机直传、文件盘和剩余空间。低于 20 GB 时请提前规划扩容。\':!alive||a?\'归档会在后台重试，上传和浏览仍使用本地盘。\':working?\'正在同步新文件，同步完成后可以交接。\':\'上传先写本地盘，再同步到另一台机器并归档到共享盘。\'\n el(\'hint\').textContent=message\n}\nasync function sync(writeChange=false){\n if(saving)return\n const seq=++version\n if(writeChange){saving=true;btn.disabled=true}\n try{\n  const r=await fetch(url,writeChange?{method:\'POST\',headers:{\'Content-Type\':\'application/json\'},body:JSON.stringify({node:sel.value})}:{cache:\'no-store\'})\n  if(!r.ok){const err=await r.json().catch(()=>({}));throw Error(typeof err.detail===\'string\'?err.detail:\'读取或保存设置失败，请重试。\')}\n  const d=await r.json()\n  if(seq!==version)return\n  const dirty=sel.value&&sel.value!==previous,choice=sel.value\n  sel.replaceChildren(...d.nodes.map(n=>new Option(n.name+(n.online?\'\':\' · 等待心跳\'),n.id)))\n  sel.value=dirty&&!writeChange?choice:d.preferred;previous=d.preferred\n  const name=id=>d.nodes.find(n=>n.id===id)?.name\n  msg.textContent=\'当前 \'+(name(d.actual)||\'交接中\')+\'\u3000·\u3000首选 \'+(name(d.preferred)||\'待设置\')\n  if(writeChange){notice=\'首选节点已保存，系统会在空闲时交接。\';until=Date.now()+6500}\n  status(d)\n }catch(err){\n  if(seq===version){\n   notice=err.message||\'状态暂时不可用\';until=Date.now()+10000;el(\'hint\').textContent=notice\n   if(!writeChange){msg.textContent=\'状态待更新\';for(const k of [\'node_a\',\'node_b\',\'archive\'])write(k,\'等待更新\',true)}\n  }\n }finally{if(seq===version){saving=false;btn.disabled=!sel.value}}\n}\nbtn.onclick=()=>sync(true);sync();setInterval(()=>sync(),5000)\n</script></html>\n'
