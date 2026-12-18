"""Two queued stages: expansion, then an explicit administrator confirmation."""
import json
import time
import uuid
from fastapi import Depends
from pydantic import BaseModel, Field

class ExpansionResult(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    prompt_id: str

class Confirmation(BaseModel):
    text: str = Field(min_length=1, max_length=20000)

def install(app, db, admin, worker, assigned, fail):
    @app.post('/api/worker/jobs/{jid}/expansion')
    def expanded(jid: str, body: ExpansionResult, w=Depends(worker)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            j=assigned(c,jid,w)
            if j['cancel_requested'] or j['status']=='cancelled':return {'discarded':True}
            params=json.loads(j['params'])
            if not j['preset'].startswith('flux3-') or not params.get('review_expansion'):fail(409,'不是扩写确认任务')
            if params.get('expansion_text') is not None:return {'ok':True}
            if j['status'] not in ('assigned','running','collecting','uncertain'):fail(409,'任务已结束')
            text=body.text.strip()
            if params.get('auto_generation'):
                from .prompt_expansion import complete
                return complete(c,j,params,text,body.prompt_id)
            if not text:fail(422,'扩写结果为空')
            params['expansion_text']=text
            now=time.time()
            c.execute("UPDATE jobs SET params=?,status='succeeded',prompt_id=?,error=?,updated=? WHERE id=?",
                      (json.dumps(params),body.prompt_id,'扩写完成，等待人工修改确认；尚未生图',now,jid))
            c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',
                      (jid,now,'succeeded','第一阶段扩写完成，等待人工确认，不占用生成队列'))
        return {'ok':True}

    @app.get('/api/flux-reviews')
    def pending(u=Depends(admin)):
        with db() as c:
            rows=c.execute("SELECT id,preset,params,status,error,created FROM jobs WHERE user_id=? AND preset IN ('flux3-text-v1','flux3-edit-v1') AND status IN ('queued','assigned','running','collecting','uncertain','succeeded','failed') ORDER BY created DESC",(u['id'],)).fetchall()
            result=[]
            for row in rows:
                p=json.loads(row['params'])
                if p.get('review_expansion') and not p.get('auto_generation') and not p.get('confirmed_job_id'):
                    result.append(dict(id=row['id'],preset=row['preset'],status=row['status'],error=row['error'],original=p['prompt'],expanded=p.get('expansion_text'),created=row['created']))
            return result

    @app.post('/api/jobs/{jid}/confirm-expansion')
    def confirm(jid: str, body: Confirmation, u=Depends(admin)):
        text=body.text.strip()
        if not text:fail(422,'确认后的提示词不能为空')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            j=c.execute('SELECT * FROM jobs WHERE id=? AND user_id=?',(jid,u['id'])).fetchone()
            if not j:fail(404,'任务不存在')
            p=json.loads(j['params'])
            if not p.get('review_expansion') or not j['preset'].startswith('flux3-'):fail(409,'不是扩写确认任务')
            if p.get('confirmed_job_id'):return {'id':p['confirmed_job_id']}
            if j['cancel_requested'] or j['status']!='succeeded' or not p.get('expansion_text'):fail(409,'扩写尚未完成或已取消')
            if c.execute("SELECT COUNT(*) FROM jobs WHERE user_id=? AND status='queued'",(u['id'],)).fetchone()[0]>=10:fail(429,'排队任务已达上限，请稍后确认')
            for mid in p.get('image_ids',[]):
                if not c.execute('SELECT 1 FROM media WHERE id=? AND user_id=? AND job_id IS NULL',(mid,u['id'])).fetchone():fail(409,'参考素材已清除，不能继续生成')
            child=uuid.uuid4().hex
            params={**p,'prompt':text,'original_prompt':p['prompt'],'expand_prompt':False,'review_expansion':False,'expansion_parent_id':jid}
            params.pop('expansion_text',None)
            now=time.time()
            c.execute('INSERT INTO jobs(id,user_id,request_key,preset,params,image_id,status,created,updated) VALUES(?,?,?,?,?,?,?,?,?)',
                      (child,u['id'],'flux-confirm-'+jid,j['preset'],json.dumps(params),j['image_id'],'queued',now,now))
            p['confirmed_job_id']=child
            c.execute('UPDATE jobs SET params=?,error=?,updated=? WHERE id=?',(json.dumps(p),'已确认，第二阶段生图已入队',now,jid))
            c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(child,now,'queued','人工确认后的提示词生图；扩写任务 '+jid))
        return {'id':child}

    @app.post('/api/jobs/{jid}/discard-expansion')
    def discard(jid: str, u=Depends(admin)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            j=c.execute('SELECT * FROM jobs WHERE id=? AND user_id=?',(jid,u['id'])).fetchone()
            if not j:fail(404,'任务不存在')
            p=json.loads(j['params'])
            if not p.get('review_expansion') or p.get('confirmed_job_id'):fail(409,'不是待确认任务')
            if j['status'] not in ('succeeded','failed','cancelled'):fail(409,'请先在任务列表取消正在执行的扩写任务')
            c.execute("UPDATE jobs SET status='cancelled',cancel_requested=1,error=?,updated=? WHERE id=?",('已放弃扩写结果，不提交生图',time.time(),jid))
        return {'ok':True}
