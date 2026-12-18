"""Queued, model-independent expansion using the installed FLUX captioner."""
import json
import time
import uuid

def prepare(preset, params):
    # Original parameters have already passed the selected model's validation.
    params=dict(params)
    if params.get("seed") is None:params["seed"]=-1
    if type(params["seed"]) is not int or not -1<=params["seed"]<=2**53-1:
        raise ValueError("随机种子须为 -1 或有效的非负整数")
    destination=dict(params)
    destination.update(auto_expand_prompt=False,expand_prompt=False,review_expansion=False)
    stage={k:params[k] for k in ('prompt','image_ids','seed','width','height','direction','ratio','resolution','target_worker_id') if k in params}
    stage.update(steps=16,expand_prompt=True,review_expansion=True,flux_review_revision='flux-review-v1',
                 auto_generation={'preset':preset,'params':destination})
    phase='flux3-edit-v1' if params.get('image_ids') else 'flux3-text-v1'
    from .workflows import PRESETS
    options=next(p for p in PRESETS if p['id']==phase)['size_options']
    aspect=(params.get('width') or 1024)/max(1,params.get('height') or 1024)
    option=min(options,key=lambda o:(abs(o['width']/o['height']-aspect),abs(o['resolution']-1024)))
    stage.update(option)
    return phase,stage

def complete(c,job,params,text,prompt_id):
    """Called inside the worker callback transaction. Replays return the same child."""
    if params.get('confirmed_job_id'):return {'id':params['confirmed_job_id']}
    destination=params['auto_generation'];target=destination['preset'];final=dict(destination['params'])
    now=time.time()
    if not text.strip() or len(text)>4000:
        message='扩写结果为空或超过4000字，已停止；请缩短描述或直接创作，尚未提交生图'
        c.execute("UPDATE jobs SET status='failed',error=?,updated=? WHERE id=?",(message,now,job['id']))
        c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(job['id'],now,'failed',message))
        return {'stopped':True}
    for mid in final.get('image_ids',[]):
        if not c.execute('SELECT 1 FROM media WHERE id=? AND user_id=? AND job_id IS NULL',(mid,job['user_id'])).fetchone():
            c.execute("UPDATE jobs SET status='failed',error=?,updated=? WHERE id=?",('参考素材已清除，扩写后未提交生图',now,job['id']))
            return {'stopped':True}
    # Ordinal references from the captioner map to the same ordered images in all models.
    if target.startswith('h3-image-') and final.get('image_ids'):
        text='Reference order: '+', '.join(f'image {i} = <Picture {i}>' for i in range(1,len(final['image_ids'])+1))+'.\n'+text
    if len(text)>4000:
        c.execute("UPDATE jobs SET status='failed',error=?,updated=? WHERE id=?",('扩写内容过长，尚未提交生图',now,job['id']))
        return {'stopped':True}
    if params.get('expansion_only'):
        params['expansion_text']=text
        message='扩写完成；请回到输入框确认内容后点击开始创作，尚未生图'
        c.execute("UPDATE jobs SET params=?,status='succeeded',prompt_id=?,error=?,updated=? WHERE id=?",(json.dumps(params),prompt_id,message,now,job['id']))
        c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(job['id'],now,'succeeded',message))
        return {'ok':True,'expansion_only':True}
    child=uuid.uuid4().hex
    final.update(prompt=text,original_prompt=final['prompt'],expansion_parent_id=job['id'],auto_expand_prompt=False,expand_prompt=False,review_expansion=False)
    from .image26_guard import duplicate
    old = duplicate(c, job['user_id'], target, final)
    if old:
        params.update(expansion_text=text, confirmed_job_id=old)
        message='扩写完成，相同的 Image 2.6 任务正在排队或生成，已关联原任务。'
        c.execute("UPDATE jobs SET params=?,status='succeeded',prompt_id=?,error=?,updated=? WHERE id=?",
                  (json.dumps(params),prompt_id,message,now,job['id']))
        c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(job['id'],now,'succeeded',message))
        return {'id':old}
    c.execute('INSERT INTO jobs(id,user_id,request_key,preset,params,image_id,status,created,updated) VALUES(?,?,?,?,?,?,?,?,?)',
              (child,job['user_id'],'auto-expand-'+job['id'],target,json.dumps(final),job['image_id'],'queued',now,now))
    params.update(expansion_text=text,confirmed_job_id=child)
    message='扩写完成，已自动提交所选模型生图：'+child[:12]
    c.execute("UPDATE jobs SET params=?,status='succeeded',prompt_id=?,error=?,updated=? WHERE id=?",(json.dumps(params),prompt_id,message,now,job['id']))
    c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(job['id'],now,'succeeded',message))
    c.execute('INSERT INTO events(job_id,at,status,message) VALUES(?,?,?,?)',(child,now,'queued','提示词已扩写，开始第二阶段生图；原任务 '+job['id']))
    return {'id':child}
