"""Provision a newly confirmed rental over SSH without copying old worker credentials."""
import hashlib
import json
import os
import re
import secrets
import subprocess
import threading
import time
import uuid
import httpx
from pathlib import Path

from .cloud_gpu import protect_secret
from .cloud_leader import CloudControllerUnavailable
from .cloud_transport import proxy_options
from .cloud_progress import publish, progress, failure, stop
from .cloud_preflight import prepare_assets, ensure_identity


def normalize_shell_scripts(assets):
    """Windows-authored deployment scripts must be executable by Linux bash."""
    for path in assets.glob('*.sh'):
        original=path.read_bytes()
        normalized=original.removeprefix(b'\xef\xbb\xbf').replace(b'\r\n',b'\n')
        if original!=normalized:
            path.write_bytes(normalized)


class Deployer:
    def __init__(self,s):
        self.s=s;self.thread=None;self.last=0
        self.ssh_failures={}

    def ssh_failure(self, iid):
        """Capture provider-side evidence even when SSH itself is unavailable."""
        now=time.time()
        failure=self.ssh_failures.setdefault(iid,{'since':now,'checked':0,'reason':'SSH 公钥认证失败'})
        if now-failure['checked']>=60:
            failure['checked']=now
            try:
                result=self.s.request('PUT',f'instances/request_logs/{iid}/',{'tail':'150'})
                url=result.get('result_url','')
                if url.startswith('https://'):
                    # The signed result URL is returned by the authenticated provider;
                    # never forward the API credential to this download endpoint.
                    with httpx.Client(timeout=15,follow_redirects=False,proxy=os.environ.get('COMFYLAN_OUTBOUND_PROXY')) as client:
                        response=client.get(url)
                    if response.status_code==200:
                        logs=response.text[-30000:].replace(self.s.key(),'[redacted]')
                        logs=re.sub(r'ssh-(?:ed25519|rsa)\s+\S+','[public-key]',logs)
                        folder=self.s.data/'cloud-deploy-logs';folder.mkdir(exist_ok=True)
                        (folder/f'{iid}-ssh.log').write_text(logs,encoding='utf-8')
                        if 'bad ownership or modes for file /root/.ssh/authorized_keys' in logs:
                            failure['reason']='云端 authorized_keys 属主或权限错误，SSH 拒绝认证'
            except (RuntimeError,httpx.HTTPError,OSError,ValueError):
                pass
        with self.s.lock:
            current=self.s.state()
            if current['phase']!='deploying':return
            message=failure['reason']+'；已尝试保存云端诊断日志'
            if now-failure['since']>=300:
                self.s.enable(False)
                self.s.request('PUT',f'instances/{iid}/',{'state':'stopped'})
                self.s.save({**current,'phase':'stopping','message':message+'；持续五分钟未恢复，已请求停机保留磁盘'})
                self.s.audit('system','ssh-failed',f'实例 {iid} SSH 认证持续失败，已请求停机')
            else:
                self.s.save({**current,'message':message+'；五分钟未恢复将自动停机'})

    def tick(self, raw, state):
        if self.thread and self.thread.is_alive():return
        if time.time()-self.last<20:return
        if time.time()-state['since']>7200:
            self.s.enable(False)
            self.s.request('PUT',f"instances/{self.s.config()['instance_id']}/",{'state':'stopped'})
            self.s.save({**state,'phase':'stopping','message':'部署超过两小时，已请求停机保留硬盘，避免继续消耗'})
            return
        if raw.get('actual_status')!='running':return
        self.last=time.time()
        self.thread=threading.Thread(target=self.step,args=(dict(raw),dict(state)),daemon=True)
        self.thread.start()

    def step(self,raw,state):
        cfg=self.s.config();iid=cfg['instance_id'];stage='ssh-connect'
        try:
            if not publish(self.s,iid,stage,'正在验证云端 SSH 连接'):return
            cfg=ensure_identity(self.s)
            pub=Path(cfg['ssh_key']+'.pub').read_text().strip()
            fingerprint=hashlib.sha256(pub.encode()).hexdigest()
            current=self.s.state()
            if current.get('ssh_attached')!=fingerprint:
                self.s.request('POST',f'instances/{iid}/ssh/',{'ssh_key':pub})
                publish(self.s,iid,stage,'SSH 密钥已绑定，正在连接',ssh_attached=fingerprint)
            ports=raw.get('ports') or {};port=(ports.get('22/tcp') or [{}])[0].get('HostPort')
            host=raw.get('public_ipaddr') if port else raw.get('ssh_host')
            port=port or raw.get('ssh_port')
            if not host or not port:raise RuntimeError('云实例尚未提供 SSH 地址')
            # Trust first use only at the authenticated provider's new instance endpoint.
            # An existing alias's changed key is refused by OpenSSH.
            opts=['-i',cfg['ssh_key'],'-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new',
                  '-o','HostKeyAlias=comfylan-vast-'+str(iid),'-o','UserKnownHostsFile='+cfg['known_hosts'],
                  '-o','ConnectTimeout=10','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3']
            opts.extend(proxy_options(host))
            base=['ssh',*opts,'-p',str(port),'root@'+host]
            def call(command,stdin=None,timeout=45):
                self.s.require_controller()
                p=subprocess.run(base+[command],input=stdin,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                 timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                if p.returncode:
                    if b'REMOTE HOST IDENTIFICATION HAS CHANGED' in p.stderr:
                        raise ValueError('SSH 主机指纹变化，已拒绝连接')
                    if b'Permission denied (publickey)' in p.stderr:
                        raise PermissionError('SSH public-key authentication failed')
                    details=p.stderr.decode(errors='replace')
                    known=('UNPROTECTED PRIVATE KEY','Bad permissions','Load key','Host key verification failed','bind:','Cannot assign requested address','Connection closed','Connection timed out','Connection refused','Could not resolve','No such file','Bad configuration option')
                    reason=next((word for word in known if word in details),'remote command exit '+str(p.returncode))
                    raise RuntimeError('SSH: '+reason)
                return p.stdout.decode(errors='replace').strip()
            status_command='if [ -f /workspace/cloud-prep/ready.flag ]; then echo READY; elif [ -f /workspace/cloud-prep/failed.flag ]; then echo FAILED; elif [ -f /workspace/cloud-prep/launched.flag ]; then echo WORKING; else echo EMPTY; fi'
            try:status=call(status_command)
            except (RuntimeError,subprocess.TimeoutExpired):
                alternate=(raw.get('ssh_host'),raw.get('ssh_port'))
                if not all(alternate) or alternate==(host,port):raise
                host,port=alternate
                # Both endpoints come from the authenticated provider response;
                # the instance host-key pin still applies on the fallback path.
                opts=['-i',cfg['ssh_key'],'-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new',
                      '-o','HostKeyAlias=comfylan-vast-'+str(iid),'-o','UserKnownHostsFile='+cfg['known_hosts'],
                      '-o','ConnectTimeout=10','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3',*proxy_options(host)]
                base=['ssh',*opts,'-p',str(port),'root@'+host]
                status=call(status_command)

            self.ssh_failures.pop(iid,None)
            assets=self.s.market.asset_dir
            def upload(files,timeout):
                self.s.require_controller()
                result=subprocess.run(['scp',*opts,'-P',str(port),*[str(f) for f in files],f'root@{host}:/workspace/cloud-prep/'],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                if result.returncode:raise RuntimeError('文件上传失败，请检查 SSH 连接和后台资源文件权限')
            if status=='FAILED':
                # Preserve diagnostic evidence locally before releasing the GPU.
                try:
                    logs=call('tail -n 100 /workspace/logs/deploy.log 2>/dev/null; cat /workspace/cloud-prep/network-check.json 2>/dev/null; tail -c 2000 /workspace/logs/model-download.log 2>/dev/null; true')
                    folder=self.s.data/'cloud-deploy-logs';folder.mkdir(exist_ok=True)
                    (folder/f'{iid}.log').write_text(logs,encoding='utf-8')
                except (RuntimeError,subprocess.TimeoutExpired,OSError):pass
                with self.s.lock:
                    if self.s.state()['phase']=='deploying':
                        self.s.enable(False)
                        self.s.request('PUT',f'instances/{iid}/',{'state':'stopped'})
                        self.s.save({**state,'phase':'stopping','message':'部署失败，已请求停机保留日志和硬盘；需要检查部署日志'})
                        self.s.audit('system','deploy-failed',f'实例 {iid} 部署失败，停止计费 GPU，保留硬盘')
                return
            if status=='EMPTY':
                stage='asset-validation'
                prepare_assets(self.s,assets)
                call('mkdir -p /workspace/cloud-prep /workspace/logs')
                normalize_shell_scripts(assets)
                # Start model transfer from a tiny stdlib-only bundle before source upload.
                early=('download_models.py','probe_sources.py','models.lock.json','network_preflight.py')
                stage='downloader-upload'
                publish(self.s,iid,stage,'正在上传模型下载工具')
                upload([assets/n for n in early],120)
                stage='network-check'
                check=call("if [ ! -f /workspace/cloud-prep/network-check.json ]; then python /workspace/cloud-prep/network_preflight.py; fi; cat /workspace/cloud-prep/network-check.json",timeout=90)
                report=json.loads(check.splitlines()[-1])
                if not report.get('passed'):
                    call('touch /workspace/cloud-prep/failed.flag')
                    with self.s.lock:
                        self.s.save({**state,'message':'模型源测速低于 20 MiB/s 或不可达，已停止部署，等待自动停机'})
                    return
                call('if command -v curl >/dev/null && command -v python >/dev/null && command -v flock >/dev/null; then nohup flock -n /workspace/model-prefetch.lock python -u /workspace/cloud-prep/download_models.py --profile all --dest /workspace/ComfyUI/models > /workspace/logs/model-download.log 2>&1 < /dev/null & fi')
                with self.s.lock:
                    current=self.s.state()
                    if current['phase']!='deploying':return
                    self.s.save({**current,'message':'模型源测速已通过，模型下载与代码包上传并行进行中'})
                files=[str(p) for p in assets.iterdir() if p.is_file() and p.name not in early]
                stage='source-upload'
                upload([Path(f) for f in files],180)
                with self.s.lock:
                    if self.s.state()['phase']!='deploying':return
                    cfg=self.s.config()
                    token_name=f'cloud-token-{iid}'
                    if not cfg.get('worker_id'):
                        wid=uuid.uuid4().hex;token=secrets.token_urlsafe(40)
                        self.s.stored_secret(token_name,token)
                        with self.s.db() as c:
                            c.execute('INSERT INTO workers(id,name,token,enabled) VALUES(?,?,?,0)',
                                      (wid,f'CLOUD-{iid}',hashlib.sha256(token.encode()).hexdigest()))
                        cfg['worker_id']=wid
                        self.s.market.switch(cfg)
                    token=self.s.stored_secret(token_name)
                private={'server':'http://127.0.0.1:18091','api_prefix':'/api','token':token,
                         'comfy':'http://127.0.0.1:8188','state_dir':'/workspace/ComfyLAN/worker/state'}
                call("umask 077; cat > /workspace/cloud-prep/worker-config.json",json.dumps(private).encode())
                with self.s.lock:
                    if self.s.state()['phase']!='deploying':return
                    call("touch /workspace/cloud-prep/launched.flag; nohup bash /workspace/cloud-prep/deploy.sh > /workspace/logs/deploy.log 2>&1 < /dev/null &")
                    self.s.save({**state,'message':'正在安装环境、下载并校验模型；完成后自动检查预设并接入'})
                return
            if status=='WORKING':
                stage='progress-check'
                exists=call('test -f /workspace/cloud-prep/deployment_report.py && echo yes || echo no')
                if exists!='yes':upload([assets/'deployment_report.py'],60)
                report=json.loads(call('python /workspace/cloud-prep/deployment_report.py'))
                progress(self.s,iid,report)
                return
            if status=='READY':
                current=self.s.state()
                ready_since=current.get('ready_since') or time.time()
                publish(self.s,iid,'node-connection','环境校验通过，正在确认节点回连',ready_since=ready_since)
                if time.time()-ready_since>600:
                    stop(self.s,iid,'环境已就绪但节点十分钟未回连，已请求停机保留环境')
                    return
                with self.s.lock:
                    if self.s.state()['phase']!='deploying':return
                    self.s.connect(raw)
                    w=self.s.worker()
                    if w and w['online'] and w['info'].get('ready') and w['last_seen']>state['since']:
                        cfg=self.s.config();cfg['new_deployment']=False
                        self.s.market.switch(cfg)
                        self.s.enable(True)
                        self.s.save({'phase':'idle','jobs':[],'message':'新机环境及模型校验通过，节点已就绪并开始接单'})
                        self.s.audit('system','deployed',f'实例 {iid} 部署完成，独立节点已接入')
                        self.s.market.remember(self.s.config())
        except CloudControllerUnavailable:
            return
        except PermissionError:
            self.ssh_failure(iid)
        except (RuntimeError,subprocess.TimeoutExpired,OSError,ValueError) as exc:
            labels={'ssh-connect':'云端连接失败','asset-validation':'部署资源包校验失败','downloader-upload':'模型下载工具上传失败','network-check':'模型源测速失败','source-upload':'代码包上传失败','progress-check':'读取远端部署进度失败'}
            failure(self.s,iid,stage,labels.get(stage,'部署阶段失败')+'（'+(str(exc)[:160] if isinstance(exc,RuntimeError) else type(exc).__name__)+'）')
