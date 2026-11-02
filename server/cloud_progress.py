"""Persist progress and bounded retries so service restarts don't reset limits."""
import time


def publish(service, iid, stage, message, **values):
    with service.lock:
        current = service.state()
        if service.config().get('instance_id') != iid or current.get('phase') != 'deploying':
            return False
        current.update(stage=stage, message=message, updated_at=time.time(), **values)
        service.save(current)
        return True


def progress(service, iid, report):
    now = time.time()
    current = service.state()
    previous = current.get('progress', {})
    received, total = report['received_bytes'], report['total_bytes']
    advanced = received > previous.get('received_bytes', -1)
    elapsed = now - previous.get('observed_at', now)
    speed = max(0, received - previous.get('received_bytes', received))/elapsed if elapsed > 0 else 0
    stage = 'model-download' if received < total else 'model-validation'
    message = f'模型下载 {received/1e9:.1f}/{total/1e9:.1f} GB'
    if speed:message += f' · {speed/1024**2:.1f} MiB/s'
    if received >= total:message = '模型文件已下载，正在校验并等待节点就绪'
    updated = {**report, 'observed_at':now, 'bytes_per_second':speed,
               'last_progress_at':now if advanced else previous.get('last_progress_at',now)}
    publish(service, iid, stage, message, progress=updated, consecutive_errors=0, error_since=None)
    if now - updated['last_progress_at'] > 900:
        stop(service, iid, '部署连续 15 分钟无下载或就绪进展，已请求停机保留日志与断点')


def stop(service, iid, reason):
    with service.lock:
        current = service.state()
        if service.config().get('instance_id') != iid or current.get('phase') != 'deploying':return
        service.enable(False)
        # Stop is idempotent and preserves partial downloads and diagnostics.
        service.request('PUT', f'instances/{iid}/', {'state':'stopped'})
        service.save({**current, 'phase':'stopping', 'message':reason})
        service.audit('system','deploy-protection',reason)


def failure(service, iid, stage, reason):
    current = service.state()
    same = current.get('error_stage') == stage
    count = current.get('consecutive_errors',0) + 1 if same else 1
    first = (current.get('error_since') or time.time()) if same else time.time()
    # Error text comes from our bounded stage descriptions, never subprocess arguments.
    if publish(service,iid,stage,f'{reason}；第 {count} 次失败，稍后重试',
               consecutive_errors=count,error_since=first,last_error=reason,error_stage=stage):
        if time.time()-first >= 300:
            stop(service,iid,f'{reason}；持续五分钟未恢复，已请求停机保留硬盘')
