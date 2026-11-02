"""Copy selected models from a NAS/USB distribution, checking SHA-256 atomically."""
import argparse, hashlib, json, shutil
from pathlib import Path

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        while b:=f.read(8*1024*1024):h.update(b)
    return h.hexdigest()

def sync(source,dest,profile):
    manifest=json.loads((source/'models-manifest.json').read_text(encoding='utf-8-sig'))
    dest=dest.resolve();dest.mkdir(parents=True,exist_ok=True)
    selected=[m for m in manifest['models'] if profile=='all' or profile in m['profiles']]
    for m in selected:
        src=source/'models'/m['path'];target=(dest/m['path']).resolve()
        if not target.is_relative_to(dest):raise ValueError('Unsafe manifest path')
        if not src.exists():raise FileNotFoundError(f'Missing model in distribution: {src}')
        if target.exists() and target.stat().st_size==m['bytes'] and sha(target)==m['sha256']:
            print('Verified:',m['path'],flush=True);continue
        if shutil.disk_usage(dest).free<m['bytes']+2*1024**3:raise RuntimeError('Not enough free SSD space')
        target.parent.mkdir(parents=True,exist_ok=True);partial=target.with_suffix(target.suffix+'.partial')
        print('Copying:',m['path'],flush=True);shutil.copyfile(src,partial)
        if partial.stat().st_size!=m['bytes'] or sha(partial)!=m['sha256']:raise RuntimeError('Hash mismatch: '+m['path'])
        partial.replace(target)
    print('Selected models verified.',flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);p.add_argument('--dest',required=True);p.add_argument('--profile',choices=['image','video','quality-image','quality-video','all'],default='all');a=p.parse_args()
    sync(Path(a.source),Path(a.dest),a.profile)
