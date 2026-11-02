"""Persisted, explicitly authorized batch completion and instance destruction."""
import json
import time
from pathlib import Path


def allows(state, worker_id, job_id):
    if not state.get('destroy_after_batch') or worker_id != state.get('worker_id'):
        return True
    return not state.get('delete_requested_at') and job_id in state.get('jobs', [])


def tick(service, state):
    cfg = service.config()
    iid, wid = state['instance_id'], state['worker_id']
    if cfg.get('instance_id') != iid or cfg.get('worker_id') != wid:
        raise RuntimeError('收尾实例身份已变化，已阻止销毁')
    with service.db() as c:
        for jid in state['jobs']:
            job = c.execute('SELECT status FROM jobs WHERE id=?', (jid,)).fetchone()
            if not job or job['status'] not in ('succeeded', 'failed', 'cancelled'):
                return
            if job['status'] == 'succeeded':
                media = c.execute('SELECT path,size FROM media WHERE job_id=?', (jid,)).fetchall()
                if not media or any(not Path(m['path']).is_file() or Path(m['path']).stat().st_size != m['size'] for m in media):
                    raise RuntimeError('批次结果尚未完整回传，已阻止销毁')
        if c.execute("SELECT 1 FROM jobs WHERE worker_id=? AND status IN ('assigned','running','collecting','uncertain')", (wid,)).fetchone():
            return
    service.enable(False)
    # Read the provider inventory even after an ambiguous DELETE response; a
    # missing instance confirms completion without relying on a stale cache.
    rows = service.list_instances()
    if not isinstance(rows, list):
        raise RuntimeError('无法核实云实例列表，已阻止销毁')
    present = any(str(r.get('id')) == str(iid) for r in rows)
    if present:
        if state.get('delete_requested_at'):
            # Never repeat a destructive request automatically after ambiguity.
            return
        w = service.worker()
        if not w or not w['online'] or any(w['info'].get(k) for k in ('busy', 'queue_running', 'queue_pending')):
            return
        state.update(delete_requested_at=time.time(), message='结果已完整回传，正在销毁云实例和硬盘')
        service.save(state)
        service.audit('user-request', 'batch-destroy', f'已核对批次结果，销毁实例 {iid} 及硬盘')
        service.request('DELETE', f'instances/{iid}/', {})
        return
    service.close_tunnel()
    with service.db() as c:
        row = c.execute('SELECT info FROM workers WHERE id=?', (wid,)).fetchone()
        info = json.loads(row['info']) if row else {}
        info.update(retired=True, ready=False)
        c.execute('UPDATE workers SET enabled=0,info=? WHERE id=?', (json.dumps(info), wid))
        from .database import columns
        if columns(c, 'cloud_recent'):
            c.execute('DELETE FROM cloud_recent WHERE instance_id=?', (iid,))
    cfg.update(instance_id=None, worker_id='', new_deployment=False)
    service.save_config(cfg)
    service.cache = {}
    service.save({'phase': 'idle', 'jobs': state['jobs'], 'destroyed_instance_id': iid,
                  'message': '批次任务已结束，结果已核对；云实例及硬盘已销毁', 'completed_at': time.time()})
    service.audit('system', 'batch-destroyed', f'官方实例列表确认 {iid} 已不存在')
