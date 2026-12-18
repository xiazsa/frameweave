"""Admin-only Vast lifecycle control; disk destruction is never exposed."""
import asyncio
import base64
import ctypes
import json
import math
import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field


class KeySettings(BaseModel):
    api_key: str = Field(min_length=8, max_length=512)


class CloudAction(BaseModel):
    action: str = Field(pattern='^(start|pause|resume|drain|cancel-drain|stop-deployment|cancel-start)$')


class VastHTTPError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status=status


def protect_secret(value, decrypt=False):
    key_file = os.environ.get('COMFYLAN_CLUSTER_KEY_FILE')
    if key_file or value.startswith('ha1:') or os.environ.get('COMFYLAN_HA') == '1':
        if not key_file:
            raise RuntimeError('缺少集群密钥文件，已拒绝保存或解密共享凭据')
        from cryptography.fernet import Fernet, InvalidToken
        try:
            cipher = Fernet(Path(key_file).read_bytes().strip())
            if decrypt:
                if not value.startswith('ha1:'):
                    raise RuntimeError('旧机器凭据必须先通过显式迁移导入集群')
                return cipher.decrypt(value[4:].encode()).decode()
            return 'ha1:' + cipher.encrypt(value.encode()).decode()
        except (OSError, ValueError, InvalidToken):
            raise RuntimeError('集群凭据解密或密钥读取失败') from None
    # DPAPI binds persisted credentials to the backend's Windows account.
    if os.name != 'nt':
        raise RuntimeError('此部署要求 Windows DPAPI 加密保存密钥')
    class Blob(ctypes.Structure):
        _fields_ = [('size', ctypes.c_ulong), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    raw = base64.b64decode(value) if decrypt else value.encode()
    buf = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise RuntimeError('密钥加密存储失败')
    try:
        result = ctypes.string_at(target.data, target.size)
        return result.decode() if decrypt else base64.b64encode(result).decode()
    finally:
        ctypes.windll.kernel32.LocalFree(target.data)


class CloudService:
    def __init__(self, data, db):
        self.data, self.db = data, db
        self.lock = threading.RLock()
        self.lease = None
        if os.environ.get('COMFYLAN_HA') == '1':
            from .cloud_leader import CloudLease, ControllerLock
            self.lease = CloudLease()
            self.lock = ControllerLock(self.lease)
        self.cache = {}
        self.last_attempt = 0
        self.error = ''
        self.tunnel = None
        self.tunnel_endpoint = None
        self.tunnel_attempt = 0
        self.stop_event = threading.Event()
        self.shared = None
        if os.environ.get('COMFYLAN_HA') == '1':
            from .cluster_settings import ClusterSettings
            self.shared = ClusterSettings(db)
        with db() as c:
            c.executescript('''CREATE TABLE IF NOT EXISTS cloud_state(id INTEGER PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS cloud_audit(id INTEGER PRIMARY KEY, at REAL, actor TEXT, action TEXT, message TEXT);''')
            c.execute("INSERT INTO cloud_state VALUES(1,?) ON CONFLICT(id) DO NOTHING", (json.dumps({'phase':'idle','jobs':[]}),))

    def config(self):
        if self.shared:
            return self.shared.config('cloud-gpu')
        path = self.data/'cloud-gpu.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}

    def save_config(self, value):
        if self.shared:
            return self.shared.config('cloud-gpu', value)
        path=self.data/'cloud-gpu.json';tmp=path.with_suffix('.tmp')
        tmp.write_text(json.dumps(value),encoding='utf-8');tmp.replace(path)

    def stored_secret(self, name, value=None):
        if self.shared:
            return self.shared.secret(name, value)
        path = self.data/(name+'.dpapi')
        if value is not None:
            tmp=path.with_suffix('.tmp');tmp.write_text(protect_secret(value));tmp.replace(path)
            return value
        return protect_secret(path.read_text(), True) if path.exists() else ''

    def key(self):
        env = os.environ.get('VAST_API_KEY')
        if env:
            return env
        return self.stored_secret('vast-key')

    def request(self, method, path, body=None, key=None, api_version='v0'):
        self.require_controller()
        if api_version not in ('v0','v1'):raise ValueError('Invalid API version')
        key = key or self.key()
        if not key:
            raise RuntimeError('请先在系统设置中配置 Vast API Key')
        try:
            with httpx.Client(timeout=20, follow_redirects=False, proxy=os.environ.get('COMFYLAN_OUTBOUND_PROXY')) as client:
                r = client.request(method, 'https://console.vast.ai/api/'+api_version+'/'+path,
                                   headers={'Authorization':'Bearer '+key}, json=body)
            if r.status_code in (401,403):
                raise VastHTTPError(r.status_code,'Vast 密钥无效或权限不足')
            if not r.is_success:
                detail=''
                try:
                    payload=r.json()
                    detail=str(payload.get('msg') or payload.get('error') or '')[:500].replace(key,'[redacted]')
                except (ValueError,AttributeError):pass
                raise VastHTTPError(r.status_code,f'Vast 接口暂不可用（HTTP {r.status_code}）：{detail}')
            result = r.json()
            if result.get('success') is False:
                # A retried SSH attachment is already satisfied; continue provisioning.
                if (method == 'POST' and path.startswith('instances/') and path.endswith('/ssh/')
                        and result.get('msg') == 'SSH key already associated with instance.'):
                    return {**result, 'success': True}
                raise RuntimeError('Vast 未接受操作，请查看实例状态后重试')
            return result
        except httpx.HTTPError:
            raise RuntimeError('无法连接 Vast，请检查服务器网络或代理') from None

    def list_instances(self):
        # v0 listing was retired. Never reconcile against a truncated v1 page.
        params={'select_filters':'{}','order_by':json.dumps([{'col':'id','dir':'asc'}]),'limit':25}
        rows=[];seen=set();tokens=set();total=None
        for _ in range(1000):
            page=self.request('GET','instances/?'+urlencode(params),api_version='v1')
            items=page.get('instances')
            if not isinstance(items,list):raise RuntimeError('云实例分页响应无效，已停止核对')
            for item in items:
                identity=item.get('id')
                if identity is None or identity in seen:raise RuntimeError('云实例分页重复或缺少编号，已停止核对')
                seen.add(identity);rows.append(item)
            count=page.get('total_instances')
            if count is not None:
                if total is not None and total!=count:raise RuntimeError('实例列表在分页期间发生变化，请重新核对')
                total=count
            token=page.get('next_token')
            if not token:
                if total is not None and len(rows)!=total:raise RuntimeError('实例列表不完整，已停止核对')
                return rows
            if token in tokens:raise RuntimeError('实例分页游标重复，已停止核对')
            tokens.add(token);params['after_token']=token
        raise RuntimeError('实例分页超出安全上限，已停止核对')

    def state(self):
        with self.db() as c:
            return json.loads(c.execute('SELECT value FROM cloud_state WHERE id=1').fetchone()[0])

    def save(self, state):
        with self.db() as c:
            c.execute('UPDATE cloud_state SET value=? WHERE id=1', (json.dumps(state),))

    def audit(self, actor, action, message):
        with self.db() as c:
            c.execute('INSERT INTO cloud_audit(at,actor,action,message) VALUES(?,?,?,?)',
                      (time.time(),actor,action,message))

    def worker(self):
        with self.db() as c:
            row = c.execute('SELECT id,name,enabled,last_seen,info FROM workers WHERE id=?',
                            (self.config().get('worker_id',''),)).fetchone()
        if not row:
            return None
        w = dict(row)
        w['info'] = json.loads(w['info'])
        w['online'] = time.time()-w['last_seen'] < 45
        return w

    def enable(self, enabled):
        with self.db() as c:
            c.execute('UPDATE workers SET enabled=? WHERE id=?',
                      (int(enabled),self.config().get('worker_id','')))

    def refresh(self, force=False):
        if not force and time.time()-self.last_attempt < 30:
            return
        self.last_attempt = time.time()
        try:
            account = self.request('GET','users/current/')
            iid = self.config().get('instance_id')
            raw = self.request('GET',f"instances/{iid}/")['instances'] if iid else {}
            if iid and raw is None:
                # A missing detail response must not leave stale running/deploying
                # data available to the controller. Confirm against all pages.
                self.cache = {'at':time.time(), 'balance':self.number(account.get('credit')), 'raw':{}}
                raw = next((row for row in self.list_instances()
                            if str(row.get('id')) == str(iid)), None)
                if raw is None:
                    raise RuntimeError(f'绑定的云实例 {iid} 已不在当前账户中，请核对并解除失效绑定')
            if not isinstance(raw,dict):
                raise RuntimeError('云实例数据格式异常')
            if iid and str(raw.get('id')) != str(iid):
                self.cache = {}
                raise RuntimeError('云实例编号不匹配，已停止更新状态')
            # For prepaid renter accounts, credit is the spendable console balance.
            # balance is a separate accounting field (often zero), not prepaid credit.
            self.cache = {'at':time.time(), 'balance':self.number(account.get('credit')), 'raw':raw}
            self.error = ''
        except (RuntimeError,KeyError,ValueError) as e:
            self.error = str(e) if isinstance(e,RuntimeError) else '云配置或接口数据不完整'

    @staticmethod
    def number(value):
        return float(value) if isinstance(value,(float,int)) and math.isfinite(value) else None

    def snapshot(self):
        cfg = self.config()
        r = self.cache.get('raw',{})
        # Vast storage_cost is USD / GB / month; the monthly conversion is 30 days.
        storage = self.number(r.get('storage_total_cost'))
        if storage is None:
            rate, size = self.number(r.get('storage_cost')), self.number(r.get('disk_space'))
            storage = rate*size/720 if rate is not None and size is not None else None
        running = self.number(r.get('dph_total'))
        current = storage if r.get('actual_status') in ('stopped','exited') else running
        if not cfg.get('instance_id'):current=running=storage=0
        return {'configured':bool(self.key()), 'instance_id':cfg.get('instance_id'),
                'worker_id':cfg.get('worker_id'), 'balance':self.cache.get('balance'),
                'updated_at':self.cache.get('at'), 'error':self.error,
                'instance':{k:r.get(k) for k in ('actual_status','intended_status','gpu_name','num_gpus','gpu_ram','disk_space','disk_usage','geolocation','inet_up_cost','inet_down_cost')},
                'current_hourly':current, 'running_hourly':running, 'storage_hourly':storage,
                'operation':self.state(), 'worker':self.worker()}

    def reconnect_cached(self):
        if not self.shared:return
        cached=self.shared.config('cloud-ssh-endpoint')
        cfg=self.config()
        if cached.get('instance_id')!=cfg.get('instance_id'):return
        if not 0<=time.time()-cached.get('observed_at',0)<300:return
        host,port=cached.get('host'),cached.get('port')
        if not isinstance(host,str) or not isinstance(port,int) or not 1<=port<=65535:return
        # Only an endpoint learned from the authenticated provider is cached.
        # Strict instance-specific SSH host-key pinning remains mandatory.
        self.connect({'public_ipaddr':host,'ports':{'22/tcp':[{'HostPort':port}]}},remember=False)

    def connect(self, raw, remember=True):
        cfg = self.config()
        # Use the direct port from the provider when available; otherwise its SSH proxy.
        ports = raw.get('ports') or {}
        port = (ports.get('22/tcp') or [{}])[0].get('HostPort')
        endpoint = (raw.get('public_ipaddr'),int(port)) if port else (raw.get('ssh_host'),raw.get('ssh_port'))
        if not endpoint[0] or not endpoint[1]:
            return
        if self.shared and remember:
            old=self.shared.config('cloud-ssh-endpoint')
            if (old.get('instance_id'),old.get('host'),old.get('port'))!=(cfg['instance_id'],endpoint[0],endpoint[1]) or time.time()-old.get('observed_at',0)>60:
                self.shared.config('cloud-ssh-endpoint',{'instance_id':cfg['instance_id'],'host':endpoint[0],'port':int(endpoint[1]),'observed_at':time.time()})
        if self.tunnel and self.tunnel.poll() is None:
            if endpoint == self.tunnel_endpoint:
                return
            self.close_tunnel()
        if time.time()-self.tunnel_attempt < 15:
            return
        self.tunnel_attempt = time.time()
        from .cloud_transport import proxy_options
        local_port=int(os.environ.get('COMFYLAN_CLOUD_LOCAL_PORT','8091'))
        if not 1 <= local_port <= 65535:raise RuntimeError('无效平台监听端口')
        command = ['ssh',*proxy_options(endpoint[0]),'-N','-T','-p',str(endpoint[1]),'-i',cfg['ssh_key'],
                   '-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
                   '-o','HostKeyAlias=comfylan-vast-'+str(cfg['instance_id']),
                   '-o','UserKnownHostsFile='+cfg['known_hosts'],'-o','ExitOnForwardFailure=yes',
                   '-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3',
                   '-o','ConnectTimeout=10','-R',f'127.0.0.1:18091:127.0.0.1:{local_port}','root@'+endpoint[0]]
        from .cloud_process import spawn_tunnel,release_tunnel
        if self.tunnel:release_tunnel(self.tunnel)
        self.tunnel = spawn_tunnel(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        self.tunnel_endpoint = endpoint

    def close_tunnel(self):
        from .cloud_process import release_tunnel
        if self.tunnel:release_tunnel(self.tunnel)
        if self.tunnel and self.tunnel.poll() is None:
            self.tunnel.terminate()
            try:self.tunnel.wait(timeout=5)
            except subprocess.TimeoutExpired:self.tunnel.kill()
        self.tunnel = None

    def action(self, action, actor):
        with self.lock:
            cfg, state = self.config(), self.state()
            if state['phase'] in ('deploying','deploy-failed') or (state['phase']=='starting' and action=='cancel-start'):
                if action not in ('stop-deployment','cancel-start'):raise RuntimeError('新机部署期间只能停止部署并保留硬盘')
                with self.db() as c:
                    if c.execute("SELECT 1 FROM jobs WHERE worker_id=? AND status IN ('assigned','running','collecting','uncertain')",(cfg.get('worker_id',''),)).fetchone():
                        raise RuntimeError('节点仍有未完成任务，不能直接中止')
                self.enable(False)
                self.request('PUT',f"instances/{cfg['instance_id']}/",{'state':'stopped'})
                self.save({'phase':'stopping','jobs':[],'message':'启动或部署已中止，正在停机并保留硬盘'})
                self.audit(actor,action,'停止新机部署并保留硬盘')
                return
            if action in ('stop-deployment','cancel-start'):raise RuntimeError('当前没有可中止的启动或部署')
            if not cfg.get('instance_id') or (not self.worker() and not cfg.get('new_deployment')):
                raise RuntimeError('尚未绑定云实例与平台节点')
            if action == 'pause':
                self.enable(False)
                if state['phase']=='starting':
                    state['auto_enable']=False
                    self.save(state)
            elif action == 'cancel-drain':
                if state['phase'] != 'draining':
                    raise RuntimeError('当前没有可取消的停机计划')
                self.save({'phase':'idle','jobs':[],'message':'停机计划已取消；节点仍暂停接单'})
            elif action == 'drain':
                if state['phase'] in ('starting','stopping'):
                    raise RuntimeError('请等待当前启停操作完成')
                if state['phase']=='draining':return
                self.refresh(True)
                if self.error:raise RuntimeError(self.error)
                if self.cache['raw'].get('actual_status')!='running':
                    raise RuntimeError('实例当前未运行')
                with self.db() as c:
                    c.execute('BEGIN IMMEDIATE')
                    c.execute('UPDATE workers SET enabled=0 WHERE id=?',(cfg['worker_id'],))
                    jobs=[r[0] for r in c.execute("SELECT id FROM jobs WHERE worker_id=? AND status IN ('assigned','running','collecting','uncertain')",(cfg['worker_id'],))]
                    c.execute('UPDATE cloud_state SET value=? WHERE id=1',(json.dumps({'phase':'draining','jobs':jobs,'since':time.time(),'message':'等待任务结束与结果保存'}),))
            else:
                if state['phase'] in ('draining','stopping'):
                    raise RuntimeError('请先取消停机计划或等待停机完成')
                self.refresh(True)
                if self.error:raise RuntimeError(self.error)
                w = self.worker()
                if action == 'resume':
                    if self.cache['raw'].get('actual_status')!='running' or not w['online'] or not w['info'].get('ready'):
                        raise RuntimeError('实例与节点尚未就绪，不能恢复接单')
                    self.enable(True)
                else:
                    if state['phase']=='starting':return
                    if self.cache.get('balance') is None or self.cache['balance']<=0:
                        raise RuntimeError('余额不足或余额不可用，请先检查账户')
                    self.enable(False)
                    self.request('PUT',f"instances/{cfg['instance_id']}/",{'state':'running'})
                    self.save({'phase':'deploying' if cfg.get('new_deployment') else 'starting','jobs':[],'since':time.time(),'auto_enable':True,'message':'等待 GPU 启动与节点就绪'})
            self.audit(actor,action,'已提交操作')

    def tick(self):
        with self.lock:
            if not self.key():return
            if not self.config().get('instance_id'):
                # Idle accounts still need refreshes, including after DB failover.
                self.refresh()
                return
            # Restore an existing tunnel before potentially slow provider HTTP
            # calls; this never starts/rents a GPU or replays a provider write.
            self.reconnect_cached()
            batch = self.state()
            if batch.get('destroy_after_batch') and batch.get('delete_requested_at'):
                from .cloud_batch import tick
                tick(self, batch)
                return
            self.refresh()
            if self.error:
                # Provider HTTP outages must not hide healthy SSH/model progress.
                cached=self.cache.get('raw',{})
                if (self.state().get('phase')=='deploying' and
                        cached.get('id')==self.config().get('instance_id') and
                        cached.get('actual_status')=='running' and
                        time.time()-self.cache.get('at',0)<600):
                    self.deployer.tick(cached,self.state())
                return
            raw, state = self.cache.get('raw',{}), self.state()
            actual = raw.get('actual_status')
            if state['phase']=='deploying':
                self.deployer.tick(raw,state)
                return
            if actual=='running':self.connect(raw)
            elif actual in ('stopped','exited'):
                self.close_tunnel()
                if self.shared:self.shared.config('cloud-ssh-endpoint',{})
                self.enable(False)
            w = self.worker()
            if state.get('destroy_after_batch'):
                from .cloud_batch import tick
                tick(self, state)
                return
            if state['phase']=='starting':
                if actual=='running' and w and w['online'] and w['info'].get('ready') and w['last_seen']>state['since']:
                    self.enable(state.get('auto_enable',True))
                    self.save({'phase':'idle','jobs':[],'message':'云节点已就绪'})
                    self.audit('system','ready','云节点已就绪')
            elif state['phase']=='draining':
                self.enable(False)
                with self.db() as c:
                    active=c.execute("SELECT 1 FROM jobs WHERE worker_id=? AND status IN ('assigned','running','collecting','uncertain')",(self.config()['worker_id'],)).fetchone()
                    if active:return
                    for jid in state['jobs']:
                        job=c.execute('SELECT status FROM jobs WHERE id=?',(jid,)).fetchone()
                        if not job or job['status'] not in ('succeeded','failed','cancelled'):return
                        if job['status']=='succeeded':
                            media=c.execute('SELECT path,size FROM media WHERE job_id=?',(jid,)).fetchall()
                            if not media or any(not Path(m['path']).is_file() or Path(m['path']).stat().st_size!=m['size'] for m in media):
                                raise RuntimeError('结果文件尚未完整保存，已阻止停机')
                if not w or not w['online'] or w['info'].get('busy') or w['info'].get('queue_running') or w['info'].get('queue_pending'):
                    return
                self.request('PUT',f"instances/{self.config()['instance_id']}/",{'state':'stopped'})
                self.save({'phase':'stopping','jobs':state['jobs'],'message':'停机指令已提交，保留磁盘'})
                self.audit('system','stop','任务已结束且结果已保存，停止实例并保留磁盘')
                self.last_attempt=0
            elif state['phase']=='stopping' and actual in ('stopped','exited'):
                self.enable(False)
                self.save({'phase':'idle','jobs':[],'message':'实例已停止，磁盘保留并继续计费'})
                self.audit('system','stopped','已确认实例停止')

    def run(self):
        while not self.stop_event.is_set():
            try:
                from .controller_choice import tick as poll_controller
                eligible = not self.lease or poll_controller(self)
            except Exception as exc:
                logging.warning('Controller readiness lookup failed (%s)', type(exc).__name__)
                eligible = False
            if not eligible:
                self.close_tunnel()
                self.stop_event.wait(5)
                continue
            try:self.tick()
            except Exception as e:
                logging.warning('Cloud controller tick failed (%s)',type(e).__name__)
                self.error = str(e) if isinstance(e,RuntimeError) else '云节点管理暂时异常，请检查配置'
            self.stop_event.wait(5)
        self.close_tunnel()
        if self.lease:self.lease.close()

    def require_controller(self):
        if self.lease:self.lease.require()


def install(app, data, db, admin):
    from .cloud_leader import CloudControllerUnavailable
    from fastapi.responses import JSONResponse
    async def unavailable(request, exc):
        return JSONResponse(status_code=503,content={'detail':str(exc)},headers={'Retry-After':'5'})
    app.add_exception_handler(CloudControllerUnavailable,unavailable)
    service = CloudService(data,db)
    router = APIRouter(prefix='/api/admin/cloud',dependencies=[Depends(admin)])
    if service.lease:
        from .controller_choice import install as install_controller_choice
        install_controller_choice(router,service,admin,app)
    from .cloud_market import install_market
    from .cloud_deploy import Deployer
    install_market(router,service,admin)
    service.deployer=Deployer(service)

    @router.get('')
    def overview():
        with service.lock:return service.snapshot()

    @router.post('/refresh')
    def refresh():
        with service.lock:
            service.refresh()
            return service.snapshot()

    @router.post('/key')
    def save_key(body:KeySettings,u=Depends(admin)):
        with service.lock:
            try:
                service.request('GET','users/current/',key=body.api_key.strip())
                cfg=service.config()
                service.request('GET',f"instances/{cfg['instance_id']}/",key=body.api_key.strip())
                service.stored_secret('vast-key',body.api_key.strip())
                service.last_attempt=0
                service.refresh(True)
                service.audit(u['name'],'configure','已更新云平台凭据')
                return {'ok':True}
            except RuntimeError as e:raise HTTPException(400,str(e)) from None

    @router.post('/action')
    def action(body:CloudAction,u=Depends(admin)):
        try:service.action(body.action,u['name'])
        except RuntimeError as e:raise HTTPException(409,str(e)) from None
        return {'ok':True}

    @router.get('/audit')
    def audit(page:int=1):
        page=max(1,page)
        with db() as c:
            return {'items':[dict(r) for r in c.execute('SELECT * FROM cloud_audit ORDER BY id DESC LIMIT 20 OFFSET ?',((page-1)*20,))],
                    'total':c.execute('SELECT count(*) FROM cloud_audit').fetchone()[0]}

    @app.on_event('startup')
    def start():
        service.thread=threading.Thread(target=service.run,daemon=True)
        service.thread.start()

    @app.on_event('shutdown')
    async def stop():
        service.stop_event.set()
        await asyncio.to_thread(service.thread.join,45)

    app.include_router(router)
    return service
