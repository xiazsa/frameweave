"""Outbound-only FrameWeave worker; durable local journal prevents blind resubmission."""
import argparse, hashlib, json, logging, os, sys, threading, time, subprocess, math
from pathlib import Path
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server.workflows import PRESETS, build, compatible, WAN_BASELINE, SAMPLING_REVISION
from worker.central_client import CentralClient

log=logging.getLogger('worker')
logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
logging.getLogger('httpx').setLevel(logging.WARNING)

def gpu_metrics(index=0):
    """Read the selected ComfyUI GPU. Missing telemetry stays unknown, never zero."""
    try:
        result=subprocess.run(['nvidia-smi',f'--id={index}','--query-gpu=utilization.gpu,memory.used','--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=3,check=True,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        utilization,used=[float(v.strip()) for v in result.stdout.strip().splitlines()[0].split(',')]
        if not math.isfinite(utilization) or not math.isfinite(used) or not 0<=utilization<=100 or used<0:return {}
        return {'gpu_utilization':utilization,'vram_used':used/1024,'metrics_at':time.time()}
    except (OSError,ValueError,IndexError,subprocess.SubprocessError):return {}

def result_outputs(history):
    """Collect saved artifacts, never LoadVideo/preview UI entries in history."""
    prompt=history.get('prompt',[])
    graph=prompt[2] if len(prompt)>2 and isinstance(prompt[2],dict) else None
    # Every platform-owned workflow saves its final image/video at node 9.
    # The fallback also supports older histories without the submitted graph.
    saved={str(k) for k,n in graph.items() if n.get('class_type') in ('SaveImage','SaveVideo')} if graph is not None else {'9'}
    for node_id,output in history.get('outputs',{}).items():
        if str(node_id) not in saved:continue
        filtered={}
        for key in ('images','gifs','videos'):
            filtered[key]=[m for m in output.get(key,[]) if isinstance(m,dict) and m.get('type')=='output']
        yield filtered

class Agent:
    def __init__(self,config):
        self.config=config
        self.state=Path(config.get('state_dir',Path(__file__).parent/'state'));self.state.mkdir(parents=True,exist_ok=True)
        self.central=CentralClient(config.get('servers') or [config['server']], config['token'])
        self.comfy=httpx.Client(base_url=config.get('comfy','http://127.0.0.1:8188'),timeout=60,trust_env=False)
        self.stop=threading.Event();self.current=None
        self.release_path=Path(__file__).resolve().parents[1]/'platform-version.json'
        self.release=self.release_path.read_bytes() if self.release_path.exists() else b''
        self.prefix=config.get('api_prefix','/api/lan')+'/worker/'

    def post(self,path,**kwargs):
        r=self.central.post(self.prefix+path,**kwargs);r.raise_for_status();return r.json()

    def journal(self,jid,data=None):
        p=self.state/(jid+'.json')
        if data is None:return json.loads(p.read_text()) if p.exists() else {}
        t=p.with_suffix('.tmp')
        with t.open('w',encoding='utf-8') as f:
            json.dump(data,f);f.flush();os.fsync(f.fileno())
        t.replace(p)

    def stage_outputs(self,jid,pid,history):
        staged=[]
        for output in result_outputs(history):
            for key in ('images','gifs','videos'):
                for media in output.get(key,[]):
                    if not isinstance(media,dict) or 'filename' not in media:continue
                    ext=Path(media['filename']).suffix.lower()
                    if ext not in ('.png','.jpg','.webp','.mp4','.webm'):continue
                    identifier=hashlib.md5(json.dumps(media,sort_keys=True).encode()).hexdigest()
                    target=self.state/(jid+'-'+identifier+ext)
                    if not target.exists():
                        with self.comfy.stream('GET','/view',params={k:media[k] for k in ('filename','subfolder','type') if k in media}) as resp:
                            resp.raise_for_status()
                            tmp=target.with_suffix('.part')
                            with tmp.open('wb') as f:
                                for chunk in resp.iter_bytes():f.write(chunk)
                                f.flush();os.fsync(f.fileno())
                            tmp.replace(target)
                    staged.append({'key':identifier,'file':target.name})
        record=self.journal(jid)
        record.update(submitted=True,prompt_id=pid,outputs=staged,outputs_staged=True)
        self.journal(jid,record)

    def replay_outputs(self,jid,record):
        pid=record.get('prompt_id')
        self.event(jid,'collecting',pid)
        for media in record['outputs']:
            target=self.state/media['file']
            if target.parent.resolve()!=self.state.resolve():raise ValueError('Invalid spool path')
            with target.open('rb') as f:
                self.post('jobs/'+jid+'/output/'+media['key'],files={'file':(target.name,f)})
        if record['outputs']:self.event(jid,'succeeded',pid)
        else:self.event(jid,'failed',pid,'ComfyUI 已结束，但没有可收集的图片或视频')
        # Keep the manifest and files until the terminal event is acknowledged.
        record['outputs_acknowledged']=True
        self.journal(jid,record)
        for media in record['outputs']:(self.state/media['file']).unlink(missing_ok=True)

    def get_comfy(self,path):
        r=self.comfy.get(path);r.raise_for_status();return r.json()

    def heartbeat(self):
        while not self.stop.is_set():
            try:
                info=self.get_comfy('/object_info');stats=self.get_comfy('/system_stats');q=self.get_comfy('/queue')
                gpu=next((d for d in stats.get('devices',[]) if d.get('type')=='cuda'),{})
                missing={p['id']:compatible(info,p['id']) for p in PRESETS}
                self.post('heartbeat',json={'gpu':gpu.get('name','CPU'),'vram':gpu.get('vram_total',0)/1024**3,
                    'video_2k_revision':'video-2k-admin-v1','ready':bool(gpu),'task_control':True,'sampling_revision':SAMPLING_REVISION,'workflow_revision':WAN_BASELINE,'reference_revision':'h3-omni-20261026','reference_duration_control':True,'reference_limits_revision':'h3-1080-5-v1','presets':[k for k,v in missing.items() if not v], 'missing':missing,
                    'busy':bool(q.get('queue_running') or q.get('queue_pending')),'error':'',
                    'queue_running':len(q.get('queue_running',[])),'queue_pending':len(q.get('queue_pending',[])),
                    **(gpu_metrics(gpu.get('index',0)) if gpu else {})})
            except Exception as e:
                try:self.post('heartbeat',json={'ready':False,'error':str(e)[:300]})
                except Exception:pass
                log.warning('Heartbeat: %s',type(e).__name__)
            self.stop.wait(10)

    def event(self,jid,status,pid=None,message=''):
        return self.post('jobs/'+jid+'/event',json={'status':status,'prompt_id':pid,'message':message[:4000]})

    def locate(self,jid):
        q=self.get_comfy('/queue')
        for item in q.get('queue_running',[])+q.get('queue_pending',[]):
            if len(item)>3 and item[3].get('comfylan_job')==jid:return item[1]
        history=self.get_comfy('/history?max_items=1000')
        for pid,item in history.items():
            prompt=item.get('prompt',[])
            if len(prompt)>3 and prompt[3].get('comfylan_job')==jid:return pid
        return None

    def run_job(self,j):
        jid=j['id'];journal=self.journal(jid);pid=j.get('prompt_id') or journal.get('prompt_id')
        if journal.get('outputs_staged'):
            if not journal.get('outputs_acknowledged'):self.replay_outputs(jid,journal)
            return
        if not pid and (journal.get('submitted') or j['status']!='assigned'):
            pid=self.locate(jid)
            if not pid:
                self.event(jid,'uncertain',message='提交状态不确定；未自动重跑。请检查 worker 的队列、历史和日志。')
                return
        if not pid:
            if self.cancel_requested(jid):
                self.event(jid,'cancelled',message='管理员取消，尚未提交引擎');return
            filenames=[]
            image_ids=j['params'].get('image_ids') or ([j['image_id']] if j.get('image_id') else [])
            for index,_ in enumerate(image_ids):
                r=self.central.get(self.prefix+'jobs/'+jid+'/input',params={'index':index});r.raise_for_status()
                uploaded=self.comfy.post('/upload/image',files={'image':(jid+'-'+str(index)+'.png',r.content,'image/png')},data={'overwrite':'true','subfolder':'FrameWeave'})
                uploaded.raise_for_status();u=uploaded.json();filenames.append((u.get('subfolder','')+'/'+u['name']).lstrip('/'))
            params=dict(j['params'])
            for kind,ids,suffix,mime in [('video',params.get('video_ids') or ([params['video_id']] if params.get('video_id') else []),'.mp4','video/mp4'),('audio',params.get('audio_ids',[]),'.wav','audio/wav')]:
                names=[]
                for index,_ in enumerate(ids):
                    r=self.central.get(self.prefix+'jobs/'+jid+'/input',params={'kind':kind,'index':index});r.raise_for_status()
                    uploaded=self.comfy.post('/upload/image',files={'image':(jid+'-'+kind+'-'+str(index)+suffix,r.content,mime)},data={'overwrite':'true'})
                    uploaded.raise_for_status();u=uploaded.json();names.append((u.get('subfolder','')+'/'+u['name']).lstrip('/'))
                params['_'+kind+'_files']=names
            graph,_=build(j['preset'],params,filenames if j['preset']=='h3-reference-video-v1' else filenames or 'input.png',jid)
            if self.cancel_requested(jid):
                self.event(jid,'cancelled',message='管理员取消，尚未提交引擎');return
            # Write intent BEFORE submitting. A lost response is reconciled, never blindly retried.
            self.journal(jid,{'submitted':True,'at':time.time()})
            try:
                r=self.comfy.post('/prompt',json={'prompt':graph,'client_id':'comfylan-'+jid,'extra_data':{'comfylan_job':jid}})
                if r.status_code==400:
                    self.event(jid,'failed',message='工作流校验失败: '+r.text[:3000]);return
                r.raise_for_status();pid=r.json()['prompt_id']
                self.journal(jid,{'submitted':True,'prompt_id':pid})
            except Exception:
                self.event(jid,'uncertain',message='提交响应丢失，等待核对 ComfyUI 执行状态');raise
        self.event(jid,'running',pid)
        while not self.stop.wait(3):
            history=self.get_comfy('/history/'+pid)
            if pid in history:
                h=history[pid]
                if h.get('status',{}).get('status_str')=='error':
                    if self.journal(jid).get('stop_dispatched'):
                        self.event(jid,'cancelled',pid,'管理员结束任务，引擎已确认停止');return
                    self.event(jid,'failed',pid,json.dumps(h.get('status',{}),ensure_ascii=False));return
                if not h.get('status',{}).get('completed'):continue
                self.stage_outputs(jid,pid,h)
                self.replay_outputs(jid,self.journal(jid))
                return
            q=self.get_comfy('/queue')
            if not any(x[1]==pid for x in q.get('queue_running',[])+q.get('queue_pending',[])):
                if pid in self.get_comfy('/history/'+pid):continue
                if self.journal(jid).get('stop_dispatched'):
                    self.event(jid,'cancelled',pid,'管理员结束任务，引擎队列已确认移除');return
                self.event(jid,'uncertain',pid,'任务已不在队列或历史中；可能引擎重启，等待人工核对');return
            if self.cancel_requested(jid):
                # Atomic, prompt-specific cancellation. Never use global /interrupt.
                response=self.comfy.post('/api/jobs/'+pid+'/cancel')
                response.raise_for_status()
                if response.json().get('cancelled'):
                    record=self.journal(jid);record['stop_dispatched']=True;self.journal(jid,record)

    def cancel_requested(self,jid):
        response=self.central.get(self.prefix+'jobs/'+jid+'/control');response.raise_for_status()
        return response.json().get('cancel_requested',False)

    def run(self):
        threading.Thread(target=self.heartbeat,daemon=True).start()
        while not self.stop.is_set():
            try:
                release=self.release_path.read_bytes() if self.release_path.exists() else b''
                if self.current is None and release != self.release:
                    self.stop.set()
                    return
                j=self.post('claim')
                if j:
                    self.current=j['id'];self.run_job(j);self.current=None
            except Exception as e:log.warning('Worker reconnecting: %s',str(e)[:250])
            self.stop.wait(5)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--config',default=str(Path(__file__).parent/'config.json'))
    args=parser.parse_args()
    lock=Path(args.config).with_suffix('.lock').open('a+b')
    if os.name=='nt':
        import msvcrt
        lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
        try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:sys.exit('Worker already running')
    Agent(json.loads(Path(args.config).read_text(encoding='utf-8-sig'))).run()
