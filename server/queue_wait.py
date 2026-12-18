"""Estimate seconds until dispatch using the current queue and compatible execution slots."""
import json
import math
import statistics
import time
from functools import lru_cache

from . import estimates, subscription
from .cloud_batch import allows
from .workflows import reference_worker_eligible


def workload(params):
    return math.prod(max(1, params.get(k) or 1) for k in ('width', 'height', 'frames', 'steps'))


def waiting(c, target, presets, cloud_ids, routing_allowed):
    now = time.time()
    models = {p['id']: p for p in presets}
    grants = {r['job_id']: r['worker_id'] for r in c.execute('SELECT job_id,worker_id FROM temporary_job_routes')}
    enabled = set()
    workers = {}
    for w in c.execute('SELECT id,info,enabled FROM workers WHERE (enabled=1 OR id IN (SELECT worker_id FROM temporary_job_routes)) AND last_seen>?', (now-45,)):
        if w['enabled']:
            enabled.add(w['id'])
        info = json.loads(w['info'])
        if info.get('ready') and not info.get('retired'):
            workers[w['id']] = info
    state = c.execute('SELECT value FROM cloud_state WHERE id=1').fetchone()
    batch = json.loads(state[0]) if state else {}
    sub = subscription.config()
    sub_status = subscription.status()
    slots = {wid: 0 for wid in workers}
    if sub.get('enabled') and sub_status.get('online') and sub_status.get('ready'):
        slots.update({f'sub:{i}': 0 for i in range(max(1,min(4,int(sub.get('concurrency',2)))))})
    slots['api-retry'] = 0

    @lru_cache(None)
    def history(pid):
        return [(r['worker_id'], json.loads(r['params']), r['duration']) for r in c.execute(
            """SELECT worker_id,params,updated-started AS duration FROM jobs
            WHERE preset=? AND status='succeeded' AND updated>started AND updated>?
            ORDER BY updated DESC LIMIT 100""", (pid,now-90*86400))]

    cache = {}
    def duration(model, params, slot):
        pid = model['id']
        sig = estimates.signature(params,model) if model['engine']!='codex' else (params.get('input_mode'),)
        key = (pid,slot,sig)
        if key in cache:
            return cache[key]
        exact = estimates.estimate(c,model,params,slot) if slot in workers else None
        if exact:
            result = max(1,exact['generation_seconds'])
        else:
            samples = []
            for other in [model]+[p for p in presets if p['id']!=pid and p['engine']==model['engine'] and ('video' in p['kind'])==('video' in model['kind'])]:
                for wid,previous,seconds in history(other['id']):
                    ratio = workload(params)/workload(previous)
                    rank = (other!=model,wid!=slot,previous.get('input_mode')!=params.get('input_mode'),abs(math.log(ratio)))
                    samples.append((rank,seconds*min(4,max(.25,ratio))))
                if other==model and samples:
                    break
            result = statistics.median(v for _,v in sorted(samples)[:7]) if samples else math.inf
        cache[key] = result
        return result

    def eligible(job, model, params):
        if model['engine']=='codex':
            if params.get('provider')=='openai_api':
                return ['api-retry']
            return [s for s in slots if s.startswith('sub:') and (sub.get('shared') or job['user_id']==sub.get('owner_id'))]
        return [wid for wid,info in workers.items() if model['id'] in info.get('presets',[])
                and info.get('vram',0)>=model['min_vram'] and (grants.get(job['id'])==wid or (wid in enabled and routing_allowed(model,wid,cloud_ids)))
                and allows(batch,wid,job['id']) and params.get('target_worker_id') in (None,'',wid)
                and all(not params.get(k) or params[k]==info.get(k) for k in
                        ('flux_review_revision','sampling_revision','workflow_revision','reference_revision'))
                and reference_worker_eligible(model,params,info)]

    active = c.execute("SELECT * FROM jobs WHERE status IN ('assigned','running','collecting','uncertain')").fetchall()
    barrier = 0
    for job in active:
        model = models.get(job['preset'])
        if not model:
            continue
        params = json.loads(job['params'])
        choices = eligible(job,model,params) if model['engine']=='codex' else [job['worker_id']]
        choices = [s for s in choices if s in slots]
        if not choices:
            continue
        slot = min(choices,key=slots.get)
        remaining = max(1,duration(model,params,slot)-max(0,now-(job['started'] or now)))
        if job['status']=='uncertain':
            remaining = math.inf
        if job['status']=='collecting':
            remaining = 1
        slots[slot] += remaining
        if model['engine']!='codex' and not job['queue_tier']:
            barrier = max(barrier,slots[slot])
    for job in c.execute("SELECT id,preset,params,user_id,queue_tier FROM jobs WHERE status='queued' ORDER BY queue_tier,COALESCE(queue_order,created),created,id"):
        model = models.get(job['preset'])
        if not model:
            continue
        params = json.loads(job['params'])
        choices = eligible(job,model,params)
        floor = barrier if job['queue_tier'] else 0
        if job['id']==target:
            wait = max(floor,min((slots[s] for s in choices),default=math.inf))
            return round(wait) if math.isfinite(wait) else None
        if not choices:
            if not job['queue_tier'] and model['engine']!='codex':
                barrier = math.inf
            continue
        slot = min(choices,key=lambda s:(slots[s],duration(model,params,s)))
        slots[slot] = max(floor,slots[slot])+duration(model,params,slot)
        if model['engine']!='codex' and not job['queue_tier']:
            barrier = max(barrier,slots[slot])
    return None
