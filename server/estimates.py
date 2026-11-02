"""Parameter-aware estimates from completed, non-overlapping executions."""
import json
import math
import statistics
import time
from .workflows import reference_worker_eligible


def signature(p, preset):
    video='video' in preset.get('kind','')
    return (p.get('input_mode',preset['defaults'].get('input_mode')),
            p.get('width'),p.get('height'),p.get('steps') or preset['sampling']['default'],
            p.get('frames',1) if video else 1,
            p.get('image_count',len(p.get('image_ids',[]))),
            p.get('video_count',len(p.get('video_ids',[]) or ([p['video_id']] if p.get('video_id') else []))),
            p.get('audio_count',len(p.get('audio_ids',[]))),
            p.get('video_audio','generated') if video else '',
            round(p.get('strength',.65),2) if preset['engine']=='sdxl' and preset['kind']=='img2img' else None,
            tuple(p.get('source_canvas_size') or []),
            p.get('workflow_revision'),p.get('reference_revision'),
            tuple((v.get('frames'),v.get('width'),v.get('height'),v.get('has_audio')) for v in p.get('reference_videos',[])),
            tuple(round(v.get('seconds',0),1) for v in p.get('reference_audios',[])))


def estimate(c, preset, params, worker_id, exclude_id=None):
    if preset.get('engine')=='codex':return None
    target=signature(params,preset)
    exact=[];near=[]
    rows=c.execute('''SELECT j.id,j.params,j.started,j.updated,
        (SELECT MIN(e.at) FROM events e WHERE e.job_id=j.id AND e.status='collecting') generated
        FROM jobs j WHERE j.status='succeeded' AND j.worker_id=? AND j.preset=?
        AND j.started IS NOT NULL AND j.id!=? AND j.updated>?
        AND NOT EXISTS(SELECT 1 FROM events e WHERE e.job_id=j.id AND e.status='uncertain')
        AND NOT EXISTS(SELECT 1 FROM jobs k WHERE k.worker_id=j.worker_id AND k.id!=j.id
            AND k.started IS NOT NULL AND k.started<j.updated AND k.updated>j.started)
        ORDER BY j.updated DESC LIMIT 200''',(worker_id,preset['id'],exclude_id or '',time.time()-90*86400)).fetchall()
    for r in rows:
        if not r['generated'] or not r['started']<r['generated']<=r['updated']:continue
        p=json.loads(r['params']);s=signature(p,preset)
        gen=r['generated']-r['started'];transfer=r['updated']-r['generated']
        if s==target:exact.append((gen,transfer))
        # Interpolation is deliberately limited: same references, revisions and input mode.
        elif all(s[i]==target[i] for i in range(len(s)) if i not in (1,2,3,4)):
            if not all(isinstance(v,(int,float)) and v>0 for v in (*s[1:5],*target[1:5])):continue
            ratio=math.prod(target[1:5])/math.prod(s[1:5])
            if .5<=ratio<=2:near.append((gen*ratio,transfer))
    samples=(exact if exact else near)[:20]
    if not samples:return None
    # Discard only extreme tails with enough evidence; keep small samples visibly uncertain.
    removed=0
    if len(samples)>=5:
        med=statistics.median(v[0] for v in samples)
        kept=[v for v in samples if med/3<=v[0]<=med*3]
        removed=len(samples)-len(kept);samples=kept
    values=[v[0] for v in samples];mean=statistics.mean(values)
    spread=max(mean*(.35 if len(values)<3 or not exact else .2),statistics.pstdev(values)*1.5)
    return {'generation_seconds':round(mean),'low_seconds':max(1,round(mean-spread)),
            'high_seconds':round(mean+spread),'transfer_seconds':round(statistics.mean(v[1] for v in samples)),
            'samples':len(samples),'excluded_outliers':removed,'match':'exact' if exact else 'similar',
            'confidence':'medium' if exact and len(samples)>=3 else 'low'}


def candidates(c,preset,params):
    rows=[]
    for w in c.execute('SELECT id,name,enabled,last_seen,info FROM workers').fetchall():
        info=json.loads(w['info'])
        if preset['id'] not in info.get('presets',[]) or info.get('vram',0)<preset['min_vram']:continue
        e=estimate(c,preset,params,w['id'])
        online=time.time()-w['last_seen']<45
        compatible=reference_worker_eligible(preset,params,info) and all(not params.get(k) or info.get(k)==params[k] for k in ('sampling_revision','workflow_revision','reference_revision'))
        rows.append({'worker_id':w['id'],'worker_name':w['name'],'available':bool(online and w['enabled'] and info.get('ready') and compatible),
                     'busy':bool(info.get('busy') or c.execute("SELECT 1 FROM jobs WHERE worker_id=? AND status IN ('assigned','running','collecting','uncertain')",(w['id'],)).fetchone()),'estimate':e})
    rows.sort(key=lambda v:(not v['available'],v['estimate']['generation_seconds'] if v['estimate'] else float('inf')))
    return rows
