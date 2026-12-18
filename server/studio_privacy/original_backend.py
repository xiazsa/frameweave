"""Run an original studio API in a private per-session directory on loopback."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import time
from threading import Lock
import httpx
from .process_group import ProcessGroup

import sys
from ..shared_capacity import RUNTIME, DATA
MAIN = Path(__file__).resolve().parents[2]
PYTHON = Path(sys.executable)

PRIVATE_HOST = os.environ.get('FRAMEWEAVE_PRIVATE_HOST','').upper()
PRIVATE_GPU = os.environ.get('FRAMEWEAVE_PRIVATE_GPU','')

def verify_private_node():
    if not PRIVATE_HOST or not PRIVATE_GPU or socket.gethostname().upper()!=PRIVATE_HOST:
        raise RuntimeError('请在指定的无痕主机上运行')
    result=subprocess.run(['nvidia-smi','-i',PRIVATE_GPU,'--query-gpu=uuid','--format=csv,noheader'],
                          capture_output=True,text=True,timeout=5,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or result.stdout.strip()!=PRIVATE_GPU:
        raise RuntimeError('指定的无痕 GPU 不可用')

def isolated_environment(folder):
    # Never inherit the PostgreSQL DSN, HA discovery, NAS storage or worker tokens.
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(('COMFYLAN_', 'FRAMEWEAVE_', 'CANVAS_', 'CODEX_', 'OPENAI_', 'PYTHON','VAST_', 'GITHUB_', 'GH_', 'AWS_'))}
    tmp=folder/'tmp'
    tmp.mkdir(exist_ok=True)
    env.update(COMFYLAN_PRIVATE_CHILD='1',COMFYLAN_DATA=str(folder/'data'),CANVAS_STORAGE_ROOT=str(folder/'assets'),
               TMP=str(tmp),TEMP=str(tmp),TMPDIR=str(tmp),PYTHONDONTWRITEBYTECODE='1',
               CODEX_HOME=str(folder/'subscription-home'),FRAMEWEAVE_RUNTIME_DIR=str(RUNTIME))
    if os.environ.get('COMFYLAN_DATA'):env['COMFYLAN_QUEUE_DATA']=os.environ['COMFYLAN_DATA']
    return env

def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        return sock.getsockname()[1]

class OriginalBackend:
    def __init__(self,folder,owner):
        verify_private_node()
        self.folder=folder
        self.execution_lock=Lock()
        self.comfy_process=None
        self.subscription_process=None
        self.token=secrets.token_urlsafe(32)
        self.env=isolated_environment(folder)
        self.port=free_port()
        self.client=httpx.Client(base_url=f'http://127.0.0.1:{self.port}',trust_env=False,
                                 cookies={'comfylan_session':self.token},timeout=60)
        shutil.copytree(MAIN/'server',folder/'server',ignore=shutil.ignore_patterns('__pycache__','*.before*'))
        (folder/'data').mkdir()
        with closing(sqlite3.connect(folder/'data/platform.db')) as c, c:
            c.execute("""CREATE TABLE workers(id TEXT PRIMARY KEY NOT NULL CHECK(id='private-local'),
                       name TEXT,token TEXT UNIQUE,enabled INTEGER DEFAULT 1,last_seen REAL DEFAULT 0,info TEXT DEFAULT '{}')""")
            c.execute('CREATE TABLE users(id TEXT PRIMARY KEY,name TEXT UNIQUE,password TEXT,role TEXT,created REAL)')
            c.execute('CREATE TABLE sessions(token TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),expires REAL)')
            c.execute('INSERT INTO users(id,name,role,created) VALUES(?,?,?,?)',(owner,'private','admin',time.time()))
            c.execute('INSERT INTO sessions VALUES(?,?,?)',(hashlib.sha256(self.token.encode()).hexdigest(),owner,time.time()+86400))
        config_file=DATA/'subscription-config.json'
        if config_file.exists() and os.environ.get('FRAMEWEAVE_PRIVATE_AUTH_FILE'):
            cfg=json.loads(config_file.read_text(encoding='utf-8'))
            cfg['codex_home']=str(folder/'subscription-home')
            (folder/'data/subscription-config.json').write_text(json.dumps(cfg),encoding='utf-8')
        # Use the same release's handlers and workflows. No external account is
        # configured until explicitly bound by the private execution adapter.
        self.group=ProcessGroup()
        self.proc=self.group.start([str(PYTHON),'-B','-m','uvicorn','server.app:app','--host',
                    '127.0.0.1','--port',str(self.port),'--no-access-log'],
                    cwd=folder,env=self.env)
        try:
            for _ in range(150):
                if self.proc.poll() is not None:raise RuntimeError('private API failed to start')
                try:
                    if self.client.get('/api/health',timeout=.5).status_code==200:break
                except httpx.HTTPError:pass
                time.sleep(.1)
            else:raise TimeoutError('private API startup')
        except BaseException:
            self.close()
            raise

    def ensure_executor(self,preset):
        with self.execution_lock:
            if preset in ('codex-image-v1','codex-edit-v1'):
                if self.subscription_process is None:self.start_subscription()
            elif self.comfy_process is None:
                self.start_local_gpu()

    def enable_api(self, encrypted_secret):
        # Copy the encrypted setting, never the decrypted key or any prior jobs.
        with closing(sqlite3.connect(self.folder/'data/platform.db')) as db, db:
            db.execute('INSERT OR REPLACE INTO voice_settings(id,secret,updated) VALUES(1,?,?)',
                       (encrypted_secret,time.time()))

    def start_subscription(self):
        cfg=json.loads((DATA/'subscription-config.json').read_text(encoding='utf-8'))
        if not cfg.get('enabled'):
            return
        auth=Path(os.environ['FRAMEWEAVE_PRIVATE_AUTH_FILE'])
        private_home=self.folder/'subscription-home'
        private_home.mkdir()
        shutil.copyfile(auth,private_home/'auth.json')
        cfg['codex_home']=str(private_home)
        (self.folder/'data/subscription-config.json').write_text(json.dumps(cfg),encoding='utf-8')
        (self.folder/'data/subscription-runtime').mkdir(exist_ok=True)
        shutil.copytree(MAIN/'worker',self.folder/'worker',
                        ignore=shutil.ignore_patterns('__pycache__','*.before*','config.json','state','logs'))
        env=self.env.copy()
        proxy=os.environ.get('FRAMEWEAVE_SUBSCRIPTION_PROXY')
        if proxy:
            env.update(HTTPS_PROXY=proxy,HTTP_PROXY=proxy,ALL_PROXY=proxy,NO_PROXY='localhost,127.0.0.1')
        self.subscription_process=self.group.start([PYTHON,'-B',self.folder/'worker/subscription_agent.py'],
                                                   cwd=self.folder,env=env)

    def start_local_gpu(self):
        """Load normal node classes and models; isolate ComfyUI history, input, output and state."""
        worker_root=Path(os.environ['FRAMEWEAVE_WORKER_ROOT'])
        comfy=worker_root/'ComfyUI'
        sandbox=self.folder/'comfy'
        sandbox.mkdir()
        gpu_env=self.env.copy()
        gpu_env.update(CUDA_VISIBLE_DEVICES=PRIVATE_GPU,TEMP=str(self.folder/'tmp'),TMP=str(self.folder/'tmp'))
        args=[os.environ.get('FRAMEWEAVE_COMFY_PYTHON',sys.executable),'-B',comfy/'main.py',
              '--listen','127.0.0.1','--lowvram','--preview-method','none','--disable-auto-launch']
        port=free_port()
        args+=['--port',str(port),'--database-url','sqlite:///:memory:']
        for area in ('input','output','temp','user'):
            directory=sandbox/area
            directory.mkdir()
            args+=['--'+area+'-directory',directory]
        self.comfy_process=self.group.start(args,cwd=comfy,env=gpu_env)
        worker_token=secrets.token_urlsafe(32)
        cfg={'server':str(self.client.base_url),'comfy':f'http://127.0.0.1:{port}',
             'token':worker_token,'state_dir':str(sandbox/'state'),'api_prefix':'/api'}
        cfg_path=sandbox/'worker.json'
        cfg_path.write_text(json.dumps(cfg),encoding='utf-8')
        with closing(sqlite3.connect(self.folder/'data/platform.db')) as db, db:
            db.execute('INSERT INTO workers(id,name,token) VALUES(?,?,?)',
                       ('private-local','无痕专用节点',hashlib.sha256(worker_token.encode()).hexdigest()))
        self.agent_process=self.group.start([PYTHON,'-B',worker_root/'worker/agent.py','--config',cfg_path],
                                            cwd=worker_root,env=gpu_env)
        return port

    def has_active_jobs(self):
        with closing(sqlite3.connect(self.folder/'data/platform.db')) as db:
            return bool(db.execute("SELECT EXISTS(SELECT 1 FROM jobs WHERE status IN ('queued','assigned','running','collecting')) OR EXISTS(SELECT 1 FROM voice_jobs WHERE status='running')").fetchone()[0])

    def has_other_results(self,mid):
        with closing(sqlite3.connect(self.folder/'data/platform.db')) as db:
            return bool(db.execute("""
                SELECT EXISTS(SELECT 1 FROM jobs WHERE status IN ('queued','assigned','running','collecting'))
                    OR EXISTS(SELECT 1 FROM media WHERE job_id IS NOT NULL AND id<>?)
                    OR EXISTS(SELECT 1 FROM voice_jobs WHERE status='running' OR (status='succeeded' AND media_id<>?))
            """,(mid,mid)).fetchone()[0])

    def discard_downloaded_result(self,mid):
        with self.execution_lock, closing(sqlite3.connect(self.folder/'data/platform.db')) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT path,job_id FROM media WHERE id=?',(mid,)).fetchone()
            if not row:return
            path=Path(row[0]).resolve()
            if not path.is_relative_to(self.folder.resolve()):raise RuntimeError('invalid private result path')
            jid=row[1]
            voice=db.execute('SELECT id FROM voice_jobs WHERE media_id=?',(mid,)).fetchone()
            if not jid and not voice:return
            path.unlink(missing_ok=True)
            db.execute('DELETE FROM media_metadata WHERE id=?',(mid,))
            db.execute('DELETE FROM media WHERE id=?',(mid,))
            if voice:db.execute('DELETE FROM voice_jobs WHERE media_id=?',(mid,))
            if jid and not db.execute('SELECT id FROM media WHERE job_id=?',(jid,)).fetchone():
                db.execute('DELETE FROM events WHERE job_id=?',(jid,))
                db.execute('DELETE FROM api_retry_links WHERE retry_id=?',(jid,))
                db.execute("DELETE FROM jobs WHERE id=? AND status='succeeded'",(jid,))

    def close(self):
        self.client.close()
        self.group.close()
        self.proc.wait(timeout=10)
