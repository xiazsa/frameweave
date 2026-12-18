"""Admin voice setup; keys are encrypted and never returned by the API."""
import json,time,uuid,threading,subprocess,sys,os
from pathlib import Path
from fastapi import Depends,HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel,Field
from typing import Literal
from .cloud_gpu import protect_secret
from . import local_io
from .shared_capacity import acquire, run_with_slot
class Settings(BaseModel):
 api_key:str=Field(min_length=20,max_length=512)
class Speech(BaseModel):
 request_key:str=Field(min_length=8,max_length=80)
 text:str=Field(min_length=1,max_length=1500)
 instructions:str=Field(default='普通话，清晰自然。',max_length=1500)
 voice:Literal['marin','cedar']='marin'
 model:Literal['gpt-realtime-2.1','gpt-realtime-2.1-mini']='gpt-realtime-2.1'
def register(app,db,admin,data):
 with db() as c:
  c.executescript('''CREATE TABLE IF NOT EXISTS voice_settings(id INTEGER PRIMARY KEY,secret TEXT,updated REAL);
  CREATE TABLE IF NOT EXISTS voice_jobs(id TEXT PRIMARY KEY,user_id TEXT,request_key TEXT,params TEXT,status TEXT,media_id TEXT,error TEXT,created REAL,updated REAL,UNIQUE(user_id,request_key));''')
 @app.get('/api/voice/settings')
 def status(u=Depends(admin)):
  with db() as c:r=c.execute('SELECT updated FROM voice_settings WHERE id=1').fetchone()
  return {'configured':bool(r),'model':'gpt-realtime-2.1'}
 @app.post('/api/voice/settings')
 def save(body:Settings,u=Depends(admin)):
  key=body.api_key.strip()
  if not key.startswith('sk-') or any(x.isspace() for x in key):raise HTTPException(400,'请输入完整的 OpenAI API Key')
  encrypted=protect_secret(key)
  with db() as c:c.execute('INSERT INTO voice_settings(id,secret,updated) VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET secret=excluded.secret,updated=excluded.updated',(encrypted,time.time()))
  return {'configured':True}
 @app.get('/api/voice/setup',response_class=HTMLResponse)
 def page(u=Depends(admin)):return Path(__file__).with_name('voice_setup.html').read_text(encoding='utf-8')
 @app.get('/api/voice/jobs/{jid}')
 def getjob(jid:str,u=Depends(admin)):
  with db() as c:r=c.execute('SELECT id,status,media_id,error,created,updated FROM voice_jobs WHERE id=? AND user_id=?',(jid,u['id'])).fetchone()
  if not r:raise HTTPException(404,'任务不存在')
  return dict(r)
 def run(jid,uid,payload,key):
  folder=data/'voice';folder.mkdir(exist_ok=True);dest=folder/(jid+'.wav')
  try:
   request={**payload,'api_key':key,'output':str(dest),'proxy':os.environ.get('FRAMEWEAVE_VOICE_PROXY') or None}
   proc=subprocess.run([sys.executable,str(Path(__file__).with_name('voice_realtime.py'))],input=json.dumps(request),text=True,encoding='utf-8',capture_output=True,timeout=200)
   if proc.returncode:raise RuntimeError('配音请求失败或连接中断；未自动重试，请核对用量后再提交。')
   result=json.loads(proc.stdout);mid=uuid.uuid4().hex
   sidecar=folder/(jid+'.json')
   sidecar.write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
   with db() as c:
    c.execute('INSERT INTO media(id,user_id,path,mime,size,job_id) VALUES(?,?,?,?,?,NULL)',(mid,uid,str(dest),'audio/wav',dest.stat().st_size))
    local_io.auxiliary(c,sidecar)
    c.execute('INSERT INTO media_metadata(id,metadata) VALUES(?,?)',(mid,json.dumps(result)))
    c.execute("UPDATE voice_jobs SET status='succeeded',media_id=?,updated=? WHERE id=?",(mid,time.time(),jid))
  except Exception:
   with db() as c:c.execute("UPDATE voice_jobs SET status='uncertain',error=?,updated=? WHERE id=?",('配音未完整确认，未自动重试以避免重复计费；请核对连接及账号用量。',time.time(),jid))
 @app.post('/api/voice/jobs')
 def create(body:Speech,u=Depends(admin)):
  with db() as c:
   c.execute('BEGIN IMMEDIATE')
   old=c.execute('SELECT id FROM voice_jobs WHERE user_id=? AND request_key=?',(u['id'],body.request_key)).fetchone()
   if old:return {'id':old['id']}
   local_io.admission(192*1024**2)
   row=c.execute('SELECT secret FROM voice_settings WHERE id=1').fetchone()
   if not row:raise HTTPException(400,'请先在配音设置中保存 API Key')
   if c.execute("SELECT 1 FROM voice_jobs WHERE user_id=? AND status='running'",(u['id'],)).fetchone():raise HTTPException(409,'已有配音正在生成，请先等待完成')
   slot=acquire('voice',1)
   if slot is None:raise HTTPException(409,'配音通道正在使用，请稍后再试')
   key=protect_secret(row['secret'],True);jid=uuid.uuid4().hex;payload=body.model_dump();now=time.time()
   c.execute('INSERT INTO voice_jobs VALUES(?,?,?,?,?,NULL,NULL,?,?)',(jid,u['id'],body.request_key,json.dumps(payload), 'running',now,now))
  threading.Thread(target=run_with_slot,args=(slot,run,jid,u['id'],payload,key),daemon=True).start()
  return {'id':jid}
