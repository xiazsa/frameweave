"""Check deployment inputs before a billable rental is submitted."""
import hashlib
import json
import os
import csv
import uuid
import shutil
import subprocess
import zipfile
from pathlib import Path

REQUIRED = ('runtime-source.zip', 'runtime-source-manifest.json', 'models.lock.json',
            'deploy.sh', 'bootstrap.sh', 'download_models.py', 'probe_sources.py',
            'network_preflight.py', 'supervise_cloud.py', 'start_comfy.sh', 'start_worker.sh',
            'deployment_report.py')


def ensure_identity(service):
    try:return _ensure_identity(service)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise RuntimeError('本机 SSH 身份初始化失败，请检查后台服务权限；不会覆盖已有私钥') from exc


def _ensure_identity(service):
    """Create a host-local identity after migration; never copy another host's private key."""
    cfg = service.config()
    if Path(cfg.get('ssh_key', '')).is_file() and Path(cfg.get('ssh_key','')+'.pub').is_file():
        return cfg
    root = Path(os.environ.get('PROGRAMDATA', str(Path.home()/'.local/share')))/'FrameWeave-Cloud'/'ssh'
    root.mkdir(parents=True, exist_ok=True)
    key = root/'id_ed25519'
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    if os.name == 'nt':
        who = subprocess.run(['whoami','/user','/fo','csv','/nh'],capture_output=True,text=True,check=True,creationflags=flags)
        sid = next(csv.reader([who.stdout.strip()]))[1]
        subprocess.run(['icacls',str(root),'/inheritance:r','/grant:r',f'*{sid}:(OI)(CI)F','*S-1-5-18:(OI)(CI)F','*S-1-5-32-544:(OI)(CI)F'],capture_output=True,check=True,creationflags=flags)
    else:root.chmod(0o700)
    if not key.exists():
        subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],capture_output=True,timeout=15,check=True,creationflags=flags)
    if not Path(str(key)+'.pub').is_file():
        raise RuntimeError('本机 SSH 密钥不完整，已阻止租用；不会覆盖已有私钥')
    cfg.update(ssh_key=str(key),known_hosts=str(root/'known_hosts'))
    service.save_config(cfg)
    return cfg


def validate_assets(assets):
    assets = Path(assets)
    missing = [name for name in REQUIRED if not (assets/name).is_file()]
    if missing:
        raise RuntimeError('部署自检失败：缺少资源 ' + '、'.join(missing) + '；尚未租用计费')
    try:
        manifest = json.loads((assets/'runtime-source-manifest.json').read_text(encoding='utf-8-sig'))
        with zipfile.ZipFile(assets/'runtime-source.zip') as archive:
            if not manifest:raise ValueError('empty manifest')
            for item in manifest:
                content = archive.read(item['path'])
                if len(content) != item['bytes'] or hashlib.sha256(content).hexdigest() != item['sha256']:
                    raise ValueError('source hash mismatch')
        models = json.loads((assets/'models.lock.json').read_text(encoding='utf-8-sig'))['models']
        if not models or any(not m.get('source_verified') or m.get('bytes', 0) <= 0 or len(m.get('sha256','')) != 64 for m in models):
            raise ValueError('invalid model manifest')
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        raise RuntimeError('部署自检失败：资源包或模型清单校验未通过；尚未租用计费') from exc
    return {'model_bytes': sum(m['bytes'] for m in models), 'model_count': len(models)}


def validate_local(service, assets):
    result = prepare_assets(service, assets)
    for tool in ('ssh', 'scp', 'ssh-keygen'):
        if not shutil.which(tool):
            raise RuntimeError(f'部署自检失败：后台缺少 {tool}；尚未租用计费')
    cfg = ensure_identity(service)
    key = Path(cfg.get('ssh_key', ''))
    pub = Path(str(key)+'.pub')
    if not key.is_file() or not pub.is_file():
        raise RuntimeError('部署自检失败：当前后台缺少云 SSH 密钥，迁移配置不完整；尚未租用计费')
    try:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        probe = subprocess.run(['ssh-keygen', '-y', '-P', '', '-f', str(key)], capture_output=True, timeout=10, creationflags=flags)
        if probe.returncode or probe.stdout.decode().split()[:2] != pub.read_text().split()[:2]:
            raise ValueError('key unreadable or mismatched')
        hosts = Path(cfg['known_hosts']); hosts.parent.mkdir(parents=True, exist_ok=True)
        with hosts.open('a'):pass
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError('部署自检失败：后台服务无法读取 SSH 私钥或写入主机指纹；尚未租用计费') from exc
    return result


def prepare_assets(service, assets):
    """Recover a missing/corrupted local cache from the validated shared bundle."""
    target = Path(assets)
    try:return validate_assets(target)
    except RuntimeError:
        source = service.data/'cloud-deploy'
        if source.resolve() == target.resolve():raise
        result = validate_assets(source)
        target.mkdir(parents=True,exist_ok=True)
        for name in REQUIRED:
            temporary = target/(name+'.'+uuid.uuid4().hex+'.tmp')
            try:
                shutil.copyfile(source/name,temporary)
                temporary.replace(target/name)
            finally:temporary.unlink(missing_ok=True)
        validate_assets(target)
        return result
